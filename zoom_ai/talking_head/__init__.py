"""
TalkingHead 3D Avatar module.

Provides WebSocket-driven 3D avatar rendering using the TalkingHead library.
The avatar runs in a browser (OBS Browser Source) and receives audio from
the Python backend via WebSocket for real-time lip-sync.
"""

from zoom_ai.talking_head.ws_server import TalkingHeadServer

__all__ = ["TalkingHeadServer"]
