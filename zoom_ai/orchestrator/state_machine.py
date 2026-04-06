"""
State Machine component for Orchestrator.

Manages the states and transitions of the virtual assistant bot.
"""

from enum import Enum
from typing import Callable, Optional

from loguru import logger


class BotState(Enum):
    """Possible states for the interactive bot."""
    IDLE = "idle"            # Waiting for wake word
    LISTENING = "listening"  # Actively collecting user query
    THINKING = "thinking"    # Query sent to LLM, waiting for response
    SPEAKING = "speaking"    # Playing TTS response


class StateMachine:
    """Manages bot state transitions and callbacks."""

    def __init__(self):
        self._state = BotState.IDLE
        self._on_transition: Optional[Callable[[BotState, BotState], None]] = None

    def on_transition(self, callback: Callable[[BotState, BotState], None]):
        """Register a callback for state changes."""
        self._on_transition = callback

    def transition_to(self, new_state: BotState) -> bool:
        """
        Attempt to transition to a new state.
        Returns True if successful.
        """
        if self._state == new_state:
            return False

        old_state = self._state

        # Validate transitions
        if new_state == BotState.LISTENING and old_state != BotState.IDLE:
            logger.warning(f"Invalid transition {old_state.name} -> {new_state.name}")
            return False
            
        if new_state == BotState.THINKING and old_state != BotState.LISTENING:
            logger.warning(f"Invalid transition {old_state.name} -> {new_state.name}")
            return False

        if new_state == BotState.SPEAKING and old_state != BotState.THINKING:
            logger.warning(f"Invalid transition {old_state.name} -> {new_state.name}")
            return False

        self._state = new_state
        logger.info(f"[State] {old_state.name} -> {new_state.name}")

        if self._on_transition:
            self._on_transition(old_state, new_state)

        return True

    def reset(self):
        """Force reset to IDLE state."""
        if self._state != BotState.IDLE:
            old_state = self._state
            self._state = BotState.IDLE
            logger.info(f"[State] Reset: {old_state.name} -> IDLE")
            if self._on_transition:
                self._on_transition(old_state, BotState.IDLE)

    @property
    def current_state(self) -> BotState:
        return self._state

    def is_idle(self) -> bool:
        return self._state == BotState.IDLE

    def is_listening(self) -> bool:
        return self._state == BotState.LISTENING

    def is_thinking(self) -> bool:
        return self._state == BotState.THINKING

    def is_speaking(self) -> bool:
        return self._state == BotState.SPEAKING
