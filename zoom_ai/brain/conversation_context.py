"""
Conversation context management.

Maintains a sliding window of recent dialogue turns,
distinguishes speakers, and formats context for LLM consumption.
"""

import time
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ConversationMessage:
    """A single message in the conversation."""
    role: str           # "user" (meeting participant) or "assistant" (AI bot)
    speaker: str        # Speaker name/ID
    text: str
    timestamp: float = field(default_factory=time.time)
    is_final: bool = True

    def to_llm_format(self) -> dict:
        """Format for LLM chat completion API."""
        if self.role == "assistant":
            return {"role": "assistant", "content": self.text}
        prefix = f"[{self.speaker}]" if self.speaker else ""
        return {"role": "user", "content": f"{prefix} {self.text}".strip()}


class ConversationContext:
    """
    Sliding-window conversation context manager.

    Keeps the most recent N messages and provides formatted
    context for LLM consumption. Handles partial vs final
    transcriptions gracefully.
    """

    def __init__(self, max_messages: int = 30, max_age_seconds: float = 600):
        self.max_messages = max_messages
        self.max_age_seconds = max_age_seconds
        self._messages: list[ConversationMessage] = []
        self._pending_partial: Optional[str] = None
        self._pending_speaker: Optional[str] = None

    def add_user_message(self, speaker: str, text: str, is_final: bool = True):
        """Add a message from a meeting participant."""
        if not text or not text.strip():
            return

        text = text.strip()
        speaker = speaker or "Unknown"

        if not is_final:
            self._pending_partial = text
            self._pending_speaker = speaker
            return

        # Final transcription — commit to history
        self._pending_partial = None
        self._pending_speaker = None

        # Merge consecutive messages from the same speaker within 5s
        if (self._messages
                and self._messages[-1].role == "user"
                and self._messages[-1].speaker == speaker
                and time.time() - self._messages[-1].timestamp < 5.0):
            prev = self._messages[-1].text

            # WLK sends progressive updates: "Be sure to" → "Be sure to follow us."
            # In this case new text CONTAINS old text, so REPLACE instead of APPEND
            if text.startswith(prev[:20]) or prev in text:
                self._messages[-1].text = text  # Replace
            else:
                self._messages[-1].text = prev + " " + text  # Append new sentence
            self._messages[-1].timestamp = time.time()
        else:
            self._messages.append(ConversationMessage(
                role="user",
                speaker=speaker,
                text=text,
            ))

        self._trim()

    def add_assistant_message(self, text: str):
        """Record the assistant's own response."""
        if not text or not text.strip():
            return
        self._messages.append(ConversationMessage(
            role="assistant",
            speaker="AI Assistant",
            text=text.strip(),
        ))
        self._trim()

    def get_recent_messages(self, n: Optional[int] = None) -> list[dict]:
        """Get recent messages formatted for LLM."""
        self._trim()
        msgs = self._messages[-(n or self.max_messages):]
        return [m.to_llm_format() for m in msgs]

    def get_pending_text(self) -> Optional[str]:
        """Get the latest partial (uncommitted) transcription."""
        return self._pending_partial

    def get_last_user_text(self) -> Optional[str]:
        """Get the last finalized user message text."""
        for m in reversed(self._messages):
            if m.role == "user":
                return m.text
        return None

    def get_last_assistant_text(self) -> Optional[str]:
        """Get the last assistant response text."""
        for m in reversed(self._messages):
            if m.role == "assistant":
                return m.text
        return None

    def message_count(self) -> int:
        return len(self._messages)

    def clear(self):
        """Clear all conversation history."""
        self._messages.clear()
        self._pending_partial = None
        self._pending_speaker = None

    def _trim(self):
        """Remove old messages exceeding window limits."""
        now = time.time()
        # Remove expired messages
        self._messages = [
            m for m in self._messages
            if now - m.timestamp < self.max_age_seconds
        ]
        # Trim to max size
        if len(self._messages) > self.max_messages:
            self._messages = self._messages[-self.max_messages:]
