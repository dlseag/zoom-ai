"""
Fuzzy Wake Word Detector for Orchestrator.

Multi-strategy detection to handle ASR errors, partial transcriptions,
and Whisper hallucinations. Zero external dependencies (uses stdlib only).

Layers:
  1. Exact substring match (fast path, 100% confidence)
  2. Fuzzy edit-distance on BOT NAME only (catches ASR typos/errors)
  3. Phonetic consonant-skeleton on BOT NAME (catches pronunciation variants)
  4. Temporal accumulation (catches split "hello" + "penny" across frames)
  5. Repetition detection (persistent caller heuristic)

IMPORTANT: Fuzzy/phonetic matching only applies to the bot_name (e.g. "penny"),
NOT to the full wake phrases. This prevents false triggers from random words
matching parts of multi-word wake phrases like "hello penny".
"""

import difflib
import re
import time
from enum import Enum
from typing import List, Optional, Tuple

from loguru import logger


class WakeResult(Enum):
    NONE = "none"
    DIRECT_CALL = "direct"       # Exact substring match
    FUZZY_MATCH = "fuzzy"        # Edit-distance / phonetic match on bot name
    TEMPORAL_MATCH = "temporal"  # Accumulated partial matches over time
    REPETITION_MATCH = "repetition"  # Persistent caller forced trigger
    ALWAYS = "always"            # Mode is set to always listen


class WakeDetector:
    """
    Multi-layered wake word detector.

    Designed to handle:
    - Whisper ASR typos ("penny" → "penne", "penney")
    - Whisper hallucinations (curate known ones in wake_words)
    - Split transcriptions ("hello" in one frame, "penny" in next)
    - Persistent callers (3+ attempts force-trigger)
    """

    # Minimum word length for fuzzy comparison (avoids noise from "a", "me", "the")
    MIN_FUZZY_WORD_LEN = 4

    def __init__(
        self,
        mode: str = "keyword",
        wake_words: Optional[List[str]] = None,
        bot_name: str = "penny",
        fuzzy_threshold: float = 0.62,
        temporal_window: float = 6.0,
        repetition_count: int = 3,
        repetition_window: float = 15.0,
    ):
        """
        Args:
            mode: "keyword" or "always".
            wake_words: Explicit wake words/phrases (exact match fast path).
            bot_name: Bot's name — the ONLY target for fuzzy/phonetic matching.
            fuzzy_threshold: Min SequenceMatcher ratio to count as fuzzy match.
            temporal_window: Seconds to accumulate partial matches.
            repetition_count: Attempts in window to force-trigger.
            repetition_window: Seconds for repetition counting.
        """
        self.mode = mode.lower()
        self.bot_name = bot_name.lower().strip()
        self.fuzzy_threshold = fuzzy_threshold
        self.temporal_window = temporal_window
        self.repetition_count = repetition_count
        self.repetition_window = repetition_window

        if wake_words is None:
            wake_words = [bot_name]

        self.wake_words = [w.strip().lower() for w in wake_words if w.strip()]

        # Prefix/booster words that increase confidence
        # but ONLY work as a multiplier on bot_name matches
        self.booster_words = {"hello", "hey", "hi", "dear", "yo"}

        # Temporal state
        self._recent_partials: List[Tuple[float, str, float]] = []
        self._attempt_timestamps: List[float] = []

        # Pre-compute phonetic encoding of bot_name
        self._bot_phonetic = self._consonant_skeleton(self.bot_name)

        logger.info(
            f"WakeDetector init: mode={self.mode}, bot={self.bot_name}, "
            f"words={self.wake_words}, fuzzy_t={self.fuzzy_threshold}, "
            f"bot_phonetic=[{self._bot_phonetic}], "
            f"temporal_w={self.temporal_window}s, "
            f"repetition={self.repetition_count}x/{self.repetition_window}s"
        )

    # ── Phonetic Encoding ──────────────────────────────────────────────

    @staticmethod
    def _consonant_skeleton(text: str) -> str:
        """
        Phonetic fingerprint: map similar consonants → canonical, strip vowels.

        Examples:
            "penny"   → "bn"   (p→b, nn deduplicated → n)
            "penne"   → "bn"   (same)
            "benny"   → "bn"   (b→b, n→n)
            "jenny"   → "jn"
            "telling" → "dln"  (t→d, l→l, n→n, g→g... wait: ng)
        """
        text = text.lower().strip()

        groups = {
            'b': 'b', 'p': 'b',            # labial stops
            'd': 'd', 't': 'd',            # dental/alveolar stops
            'g': 'g', 'k': 'g', 'c': 'g',  # velar stops
            'f': 'f', 'v': 'f',            # labiodentals
            's': 's', 'z': 's', 'x': 's',  # sibilants
            'n': 'n', 'm': 'n',            # nasals
            'l': 'l', 'r': 'l',            # liquids
            'j': 'j', 'y': 'j',            # glides
            'w': 'w',
            'h': '',                         # drop h
            'q': 'g',
        }

        skeleton = []
        for ch in text:
            if ch in groups:
                mapped = groups[ch]
                if mapped and (not skeleton or skeleton[-1] != mapped):
                    skeleton.append(mapped)

        return ''.join(skeleton)

    # ── Layer 1: Exact Match ───────────────────────────────────────────

    def _score_exact(self, text: str) -> Tuple[float, str]:
        """Fast path: check all wake words as exact substrings."""
        for word in self.wake_words:
            if word in text:
                return 1.0, f"exact:'{word}'"
        return 0.0, ""

    # ── Layer 2: Fuzzy Match (bot_name only) ───────────────────────────

    def _score_fuzzy_botname(self, text: str) -> Tuple[float, str]:
        """
        Compare each text word against the bot_name ONLY.
        NOT against wake phrases — this prevents "hello" matching "hello penny".
        Applies a length-ratio penalty so "opening" (7 chars) vs "penny" (5 chars)
        gets penalized for being too different in length.
        """
        text_words = re.split(r'[\s,.:;!?]+', text)
        best_score = 0.0
        best_detail = ""
        bot_len = len(self.bot_name)

        for text_word in text_words:
            if len(text_word) < self.MIN_FUZZY_WORD_LEN:
                continue

            ratio = difflib.SequenceMatcher(None, text_word, self.bot_name).ratio()

            # Penalize length mismatch: if word is much longer/shorter, downgrade
            len_ratio = min(len(text_word), bot_len) / max(len(text_word), bot_len)
            adjusted = ratio * (0.7 + 0.3 * len_ratio)  # mild penalty

            if adjusted > best_score:
                best_score = adjusted
                best_detail = f"fuzzy:'{text_word}'≈'{self.bot_name}'(raw={ratio:.2f},adj={adjusted:.2f})"

        if best_score >= self.fuzzy_threshold:
            return min(best_score * 1.1, 0.95), best_detail
        return 0.0, ""

    # ── Layer 3: Phonetic Similarity (bot_name only) ───────────────────

    def _score_phonetic_botname(self, text: str) -> Tuple[float, str]:
        """Compare consonant skeleton of text words against bot_name only."""
        text_words = re.split(r'[\s,.:;!?]+', text)

        for text_word in text_words:
            if len(text_word) < self.MIN_FUZZY_WORD_LEN:
                continue

            word_skel = self._consonant_skeleton(text_word)
            if not word_skel or len(word_skel) < 2:
                continue

            # Exact skeleton match
            if word_skel == self._bot_phonetic:
                return 0.85, f"phonetic:'{text_word}'→[{word_skel}]==[{self._bot_phonetic}]"

            # Fuzzy skeleton match — require longer skeletons to prevent
            # short skeletons like [nj] matching [bnj] at 0.80 ratio
            skel_ratio = difflib.SequenceMatcher(None, word_skel, self._bot_phonetic).ratio()
            if skel_ratio >= 0.80 and len(word_skel) >= 3 and len(self._bot_phonetic) >= 3:
                return 0.70, f"phonetic_fuzzy:'{text_word}'→[{word_skel}]≈[{self._bot_phonetic}]({skel_ratio:.2f})"

        return 0.0, ""

    # ── Booster Detection ──────────────────────────────────────────────

    def _has_booster(self, text: str) -> bool:
        """Check for prefix/greeting words suggesting wake intent."""
        text_words = set(re.split(r'[\s,.:;!?]+', text))
        return bool(text_words & self.booster_words)

    # ── Layer 4: Temporal Accumulation ─────────────────────────────────

    def _score_temporal(self) -> Tuple[float, str]:
        """Sum up recent partial match scores within the temporal window."""
        now = time.time()
        self._recent_partials = [
            (t, txt, s) for t, txt, s in self._recent_partials
            if now - t < self.temporal_window
        ]

        if not self._recent_partials:
            return 0.0, ""

        total = sum(s for _, _, s in self._recent_partials)
        if total >= 0.85:
            texts = [txt for _, txt, _ in self._recent_partials]
            return min(total, 0.95), f"temporal:sum={total:.2f} from [{', '.join(texts)}]"

        return 0.0, ""

    # ── Layer 5: Repetition Detection ──────────────────────────────────

    def _check_repetition(self) -> bool:
        """Force-trigger if many qualified attempts within the repetition window."""
        now = time.time()
        self._attempt_timestamps = [
            t for t in self._attempt_timestamps
            if now - t < self.repetition_window
        ]
        return len(self._attempt_timestamps) >= self.repetition_count

    # ── Main Detection Entry Point ─────────────────────────────────────

    def detect(self, text: str) -> WakeResult:
        """
        Multi-layered wake word detection.

        Returns WakeResult indicating how (or if) wake was triggered,
        plus detailed logging at every layer for debugging.
        """
        if not text:
            return WakeResult.NONE

        if self.mode == "always":
            return WakeResult.ALWAYS

        text_lower = text.lower().strip()
        now = time.time()

        # ── L1: Exact Match ────────────────────────────────────────
        score, detail = self._score_exact(text_lower)
        if score >= 0.99:
            logger.info(f"🎯 Wake[EXACT]: '{text}' → {detail}")
            self._attempt_timestamps.append(now)
            self._recent_partials.clear()
            return WakeResult.DIRECT_CALL

        # ── L2 + L3: Fuzzy + Phonetic (bot_name only) ─────────────
        fuzzy_score, fuzzy_detail = self._score_fuzzy_botname(text_lower)
        phonetic_score, phonetic_detail = self._score_phonetic_botname(text_lower)

        best_score = max(fuzzy_score, phonetic_score)
        best_detail = fuzzy_detail if fuzzy_score >= phonetic_score else phonetic_detail

        # Booster adds a small bonus (e.g. "hello" + fuzzy "penne")
        booster = 0.1 if (self._has_booster(text_lower) and best_score > 0) else 0.0
        combined = best_score + booster

        # Debug log when there's any signal
        if best_score > 0.3:
            logger.debug(
                f"Wake scores '{text}': fuzzy={fuzzy_score:.2f}, "
                f"phonetic={phonetic_score:.2f}, booster={booster:.2f}, "
                f"combined={combined:.2f}"
            )

        # Record partial match for temporal accumulation (only if above noise floor)
        if best_score > 0.4:
            self._recent_partials.append((now, text_lower, combined))
            self._attempt_timestamps.append(now)

        # Check if combined score triggers on its own
        if combined >= 0.7:
            logger.info(f"🎯 Wake[FUZZY]: '{text}' → {best_detail} (score={combined:.2f})")
            self._recent_partials.clear()
            return WakeResult.FUZZY_MATCH

        # ── L4: Temporal Accumulation ──────────────────────────────
        temporal_score, temporal_detail = self._score_temporal()
        if temporal_score > 0:
            logger.info(f"🎯 Wake[TEMPORAL]: '{text}' → {temporal_detail}")
            self._recent_partials.clear()
            return WakeResult.TEMPORAL_MATCH

        # ── L5: Repetition Heuristic ──────────────────────────────
        if self._check_repetition():
            logger.info(
                f"🎯 Wake[REPETITION]: '{text}' → "
                f"{len(self._attempt_timestamps)} attempts in {self.repetition_window}s"
            )
            self._attempt_timestamps.clear()
            self._recent_partials.clear()
            return WakeResult.REPETITION_MATCH

        # ── No trigger ────────────────────────────────────────────
        if best_score > 0.3:
            logger.debug(f"Wake miss: '{text}' best={combined:.2f} ({best_detail})")

        return WakeResult.NONE
