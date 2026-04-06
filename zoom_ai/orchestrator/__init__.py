"""
Orchestrator module — Event-driven coordination layer.

Connects input (WLK transcription) → brain (LLM) → output (TalkingHead)
with echo filtering, wake detection, and state management.
"""

from zoom_ai.orchestrator.echo_filter import EchoFilter
from zoom_ai.orchestrator.wake_detector import WakeDetector, WakeResult
from zoom_ai.orchestrator.state_machine import StateMachine, BotState
from zoom_ai.orchestrator.conversation_orchestrator import ConversationOrchestrator

__all__ = [
    "EchoFilter",
    "WakeDetector",
    "WakeResult",
    "StateMachine",
    "BotState",
    "ConversationOrchestrator",
]
