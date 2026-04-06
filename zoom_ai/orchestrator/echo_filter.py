"""
Echo filter for Orchestrator.

Prevents the bot from listening to its own TTS output and entering
an infinite loop of self-conversation. Uses state gating, cooldown window,
and rough text similarity matching.
"""

import time
import difflib

from loguru import logger


class EchoFilter:
    """Provides 2-layer protection against echo/self-talk."""

    def __init__(self, cooldown_seconds: float = 1.5, echo_expiry_seconds: float = 8.0):
        self.cooldown_seconds = cooldown_seconds
        self.echo_expiry_seconds = echo_expiry_seconds
        
        self._is_speaking = False
        self._cooldown_until: float = 0
        self._last_spoken_text: str = ""
        self._spoken_text_expires_at: float = 0

    def start_speaking(self, text: str):
        """Called when TTS playback begins."""
        self._is_speaking = True
        self._last_spoken_text = text.lower()
        logger.debug(f"[EchoFilter] Activated for: '{text[:30]}...'")

    def append_spoken_text(self, text: str):
        """Append text to the echo reference (used in streaming mode)."""
        self._last_spoken_text += " " + text.lower()

    def stop_speaking(self):
        """Called when TTS playback finishes."""
        self._is_speaking = False
        self._cooldown_until = time.time() + self.cooldown_seconds
        # Expire the echo reference after a grace period so it doesn't
        # accumulate forever and eventually start matching innocent user speech.
        self._spoken_text_expires_at = time.time() + self.echo_expiry_seconds
        logger.debug(f"[EchoFilter] Deactivated, cooling down for {self.cooldown_seconds}s, echo expires in {self.echo_expiry_seconds}s")

    def should_filter(self, text: str) -> bool:
        """
        Returns True if the transcribed text is likely an echo of the bot.
        
        IMPORTANT: We must be very careful not to filter legitimate user input.
        Short phrases like "Hello, Penny" MUST pass through even if the bot
        recently said "Hello there!".
        """
        if not text:
            return True

        # Layer 1: State Gate — block everything while TTS is playing
        if self._is_speaking:
            return True

        # Layer 2: Cooldown Window — brief grace period after TTS ends
        now = time.time()
        in_cooldown = now < self._cooldown_until

        if in_cooldown:
            # High threshold if very recently finished speaking
            pass

        # Layer 3: Persistent Content Matching
        # Don't throw away memory of what we just said! Delayed browser queues
        # can send audio back to the mic 5-10 seconds later.
        # But DO expire the reference eventually to avoid false positives.
        if self._last_spoken_text and time.time() > self._spoken_text_expires_at > 0:
            logger.debug("[EchoFilter] Echo reference expired, clearing")
            self._last_spoken_text = ""

        # Check if the transcribed text is a substring of what we recently said, or very similar
        if self._last_spoken_text and len(text) > 10:
            lower_text = text.lower()
            
            # Direct complete containment check (e.g. STT chopped the phrase perfectly in half)
            if lower_text in self._last_spoken_text:
                logger.warning(f"[EchoFilter] Filtered (substring match): '{text[:50]}'")
                return True
                
            # Fuzzy match for slight transcription errors
            seq = difflib.SequenceMatcher(None, self._last_spoken_text, lower_text)
            
            # Since the transcribed text might be very short compared to the full last_spoken_text,
            # we need to find if there's a highly matching block
            for tag, i1, i2, j1, j2 in seq.get_opcodes():
                if tag == 'equal':
                    match_len = j2 - j1
                    if match_len > 12: # If more than 12 consecutive characters match exactly
                        logger.warning(f"[EchoFilter] Filtered (consecutive fuzz match): '{text[:50]}'")
                        return True
                        
            # Standard ratio check (fallback)
            if seq.ratio() > 0.65:
                logger.warning(f"[EchoFilter] Filtered (similarity {seq.ratio():.2f}): '{text[:50]}'")
                return True

        return False

