"""
TalkingHead WebSocket Server.

Serves the TalkingHead avatar HTML page and provides a WebSocket endpoint
for the Python backend to send TTS audio and control commands to the
3D avatar rendered in the browser (OBS Browser Source).
"""

import asyncio
import base64
import json
import os
import tempfile
from pathlib import Path
from typing import Optional

from loguru import logger

try:
    import websockets
    from websockets.asyncio.server import serve as ws_serve
except ImportError:
    websockets = None

try:
    from aiohttp import web
except ImportError:
    web = None


# Directory containing static files (avatar.html, style.css, etc.)
STATIC_DIR = Path(__file__).parent


class TalkingHeadServer:
    """
    Combined HTTP + WebSocket server for TalkingHead avatar.

    - HTTP: Serves static files (avatar.html, style.css, JS modules, GLB models)
    - WebSocket: Receives commands from Python backend and forwards to browser
    """

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 8765,
        tts_provider: str = "edge",
        tts_voice: str = "zh-CN-XiaoxiaoNeural",
    ):
        self.host = host
        self.port = port
        self.tts_provider = tts_provider
        self.tts_voice = tts_voice
        self._clients: set = set()
        self._app: Optional[web.Application] = None
        self._runner: Optional[web.AppRunner] = None
        self._tts = None
        self.speak_finished_event = asyncio.Event()

    def _get_tts(self):
        """Lazy-init TTS provider."""
        if self._tts is None:
            from zoom_ai.tts import TTSManager
            self._tts = TTSManager(provider=self.tts_provider)
        return self._tts

    async def _ws_handler(self, request):
        """Handle WebSocket connections from browser clients."""
        ws = web.WebSocketResponse()
        await ws.prepare(request)

        self._clients.add(ws)
        client_ip = request.remote
        logger.info(f"[TalkingHead] Browser client connected: {client_ip} (total: {len(self._clients)})")

        try:
            async for msg in ws:
                if msg.type == web.WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                        await self._handle_client_message(ws, data)
                    except json.JSONDecodeError:
                        logger.warning(f"[TalkingHead] Invalid JSON from client: {msg.data[:100]}")
                elif msg.type == web.WSMsgType.ERROR:
                    logger.error(f"[TalkingHead] WS error: {ws.exception()}")
        finally:
            self._clients.discard(ws)
            logger.info(f"[TalkingHead] Browser client disconnected (remaining: {len(self._clients)})")

        return ws

    async def _handle_client_message(self, ws, data: dict):
        """Handle messages from browser client."""
        msg_type = data.get("type", "")

        if msg_type == "client_info":
            logger.info(f"[TalkingHead] Client info: {data.get('data', {})}")
        elif msg_type == "pong":
            pass  # Heartbeat response
        elif msg_type == "speak_finished":
            logger.info("[TalkingHead] Received speak_finished from browser")
            self.speak_finished_event.set()
        else:
            logger.debug(f"[TalkingHead] Client message: {msg_type}")

    async def _index_handler(self, request):
        """Serve avatar.html as the default page."""
        return web.FileResponse(STATIC_DIR / "avatar.html")

    async def _api_speak_handler(self, request):
        """HTTP API: POST /api/speak - Generate TTS and broadcast to browser."""
        try:
            data = await request.json()
            text = data.get("text", "")
            mood = data.get("mood", "neutral")
            lipsync_lang = data.get("lipsyncLang", "en")

            if not text:
                return web.json_response({"error": "text is required"}, status=400)

            await self.speak(text, mood=mood, lipsync_lang=lipsync_lang)
            return web.json_response({"status": "ok", "text": text})

        except Exception as e:
            logger.error(f"[TalkingHead] API speak error: {e}")
            return web.json_response({"error": str(e)}, status=500)

    async def _api_mood_handler(self, request):
        """HTTP API: POST /api/mood - Set avatar mood."""
        try:
            data = await request.json()
            mood = data.get("mood", "neutral")
            await self.set_mood(mood)
            return web.json_response({"status": "ok", "mood": mood})
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def _api_status_handler(self, request):
        """HTTP API: GET /api/status - Get server status."""
        return web.json_response({
            "status": "running",
            "clients": len(self._clients),
            "port": self.port,
        })

    def _setup_routes(self):
        """Setup HTTP routes."""
        self._app = web.Application()
        self._app.router.add_get("/", self._index_handler)
        self._app.router.add_get("/ws", self._ws_handler)

        # HTTP API endpoints for external control
        self._app.router.add_post("/api/speak", self._api_speak_handler)
        self._app.router.add_post("/api/mood", self._api_mood_handler)
        self._app.router.add_get("/api/status", self._api_status_handler)

        # Serve static files from the talking_head directory
        self._app.router.add_static("/static/", STATIC_DIR, show_index=False)

        # Serve modules directory (TalkingHead JS modules)
        modules_dir = STATIC_DIR / "modules"
        if modules_dir.exists():
            self._app.router.add_static("/modules/", modules_dir, show_index=False)

        # Serve avatars directory (GLB models)
        avatars_dir = STATIC_DIR / "avatars"
        if avatars_dir.exists():
            self._app.router.add_static("/avatars/", avatars_dir, show_index=False)

    async def start(self):
        """Start the HTTP + WebSocket server."""
        if web is None:
            raise ImportError("aiohttp is required: uv pip install aiohttp")

        self._setup_routes()
        self._runner = web.AppRunner(self._app)
        await self._runner.setup()

        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()

        logger.info(f"[TalkingHead] Server started at http://{self.host}:{self.port}")
        logger.info(f"[TalkingHead] OBS Browser Source URL: http://localhost:{self.port}")
        logger.info(f"[TalkingHead] WebSocket endpoint: ws://localhost:{self.port}/ws")

    async def stop(self):
        """Stop the server."""
        # Close all WebSocket connections
        for ws in list(self._clients):
            await ws.close()
        self._clients.clear()

        if self._runner:
            await self._runner.cleanup()
            self._runner = None

        logger.info("[TalkingHead] Server stopped")

    @property
    def has_clients(self) -> bool:
        """Check if any browser clients are connected."""
        return len(self._clients) > 0

    async def broadcast(self, message: dict):
        """Broadcast a message to all connected browser clients."""
        if not self._clients:
            logger.warning("[TalkingHead] No browser clients connected")
            return

        payload = json.dumps(message)
        dead_clients = set()

        for ws in self._clients:
            try:
                await ws.send_str(payload)
            except Exception as e:
                logger.warning(f"[TalkingHead] Send failed: {e}")
                dead_clients.add(ws)

        self._clients -= dead_clients

    async def speak(self, text: str, mood: str = "neutral", lipsync_lang: str = "en"):
        """
        Generate TTS audio and send to browser for lip-sync.

        Args:
            text: Text to speak.
            mood: Avatar mood (neutral, happy, sad, angry, etc.).
            lipsync_lang: Lip-sync language module to use.
        """
        if not self._clients:
            logger.warning("[TalkingHead] No browser clients connected, cannot speak")
            return

        tts = self._get_tts()

        # Generate TTS audio file
        audio_path = await tts.speak(text)

        try:
            # Read audio file and encode as base64
            with open(audio_path, "rb") as f:
                audio_bytes = f.read()

            audio_b64 = base64.b64encode(audio_bytes).decode("utf-8")

            # Send to browser
            await self.broadcast({
                "type": "speak_audio",
                "data": {
                    "audio": audio_b64,
                    "text": text,
                    "lipsyncLang": lipsync_lang,
                    "avatarMood": mood,
                }
            })

            logger.info(f"[TalkingHead] Speaking: {text[:50]}... ({len(audio_bytes)} bytes)")

        finally:
            # Clean up temp audio file
            Path(audio_path).unlink(missing_ok=True)

    async def speak_segment(
        self,
        text: str,
        segment_index: int = 0,
        is_last: bool = False,
        mood: str = "neutral",
        lipsync_lang: str = "en",
    ):
        """
        Generate TTS for a single sentence segment and send to browser.

        The browser queues segments and plays them sequentially.
        """
        if not self._clients:
            return

        tts = self._get_tts()
        audio_path = await tts.speak(text)

        try:
            with open(audio_path, "rb") as f:
                audio_bytes = f.read()

            audio_b64 = base64.b64encode(audio_bytes).decode("utf-8")

            await self.broadcast({
                "type": "speak_audio_segment",
                "data": {
                    "audio": audio_b64,
                    "text": text,
                    "segmentIndex": segment_index,
                    "isLast": is_last,
                    "lipsyncLang": lipsync_lang,
                    "avatarMood": mood,
                }
            })

            logger.info(
                f"[TalkingHead] Segment #{segment_index}: {text[:40]}... "
                f"({len(audio_bytes)} bytes, last={is_last})"
            )

        finally:
            Path(audio_path).unlink(missing_ok=True)

    async def set_mood(self, mood: str):
        """Set avatar mood."""
        await self.broadcast({
            "type": "mood",
            "data": {"mood": mood}
        })

    async def play_gesture(self, name: str, duration: float = 3.0, mirror: bool = False):
        """Play a gesture animation."""
        await self.broadcast({
            "type": "gesture",
            "data": {"name": name, "dur": duration, "mirror": mirror}
        })

    async def stop_speaking(self):
        """Stop current speech."""
        await self.broadcast({"type": "stop_speaking", "data": {}})

    async def send_emoji(self, emoji: str):
        """Send emoji expression."""
        await self.broadcast({
            "type": "emoji",
            "data": {"emoji": emoji}
        })


async def run_server(
    host: str = "0.0.0.0",
    port: int = 8765,
    tts_voice: str = "zh-CN-XiaoxiaoNeural",
):
    """Run the TalkingHead server standalone."""
    server = TalkingHeadServer(
        host=host,
        port=port,
        tts_voice=tts_voice,
    )
    await server.start()

    logger.info("[TalkingHead] Server running. Press Ctrl+C to stop.")
    try:
        await asyncio.Event().wait()  # Run forever
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await server.stop()


async def test_talking_head(
    port: int = 8765,
    text: str = "你好，我是你的AI助手。很高兴见到你！",
    tts_voice: str = "zh-CN-XiaoxiaoNeural",
    open_browser: bool = True,
):
    """Test the TalkingHead server with a sample speech."""
    server = TalkingHeadServer(
        port=port,
        tts_voice=tts_voice,
    )
    await server.start()

    if open_browser:
        import webbrowser
        url = f"http://localhost:{port}"
        logger.info(f"[TalkingHead] Opening browser: {url}")
        webbrowser.open(url)

    # Wait for browser client to connect
    logger.info("[TalkingHead] Waiting for browser client to connect...")
    for _ in range(30):  # Wait up to 30 seconds
        if server.has_clients:
            break
        await asyncio.sleep(1)

    if not server.has_clients:
        logger.error("[TalkingHead] No browser client connected within 30 seconds")
        await server.stop()
        return 1

    # Wait a bit for avatar to load
    await asyncio.sleep(3)

    # Send test speech
    logger.info(f"[TalkingHead] Sending test speech: {text}")
    await server.speak(text)

    # Interactive loop
    logger.info("[TalkingHead] Interactive mode. Type text to speak, or 'quit' to exit.")
    try:
        while True:
            await asyncio.sleep(0.5)
            # Keep server running for interactive testing
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await server.stop()

    return 0
