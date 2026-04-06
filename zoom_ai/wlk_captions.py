"""
WhisperLiveKit Integration

Ultra-low-latency streaming speech-to-text with speaker identification.
"""

import asyncio
import json
from typing import Optional, Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import websockets
from loguru import logger


@dataclass
class WLKCaptionEvent:
    """A caption event from WhisperLiveKit."""
    text: str
    speaker: Optional[str] = None
    confidence: float = 0.0
    language: str = "zh"
    timestamp: datetime = None
    is_final: bool = True

    def __post_init__(self):
        if self.timestamp is None:
            self.timestamp = datetime.now()


class WhisperLiveKitClient:
    """
    Client for WhisperLiveKit server.

    Connects to a running WLK server via WebSocket for ultra-low-latency transcription.
    """

    def __init__(
        self,
        server_url: str = "ws://localhost:8000/asr",
        language: str = "zh",
        diarization: bool = True,
    ):
        """
        Initialize WhisperLiveKit client.

        Args:
            server_url: WebSocket URL of the WLK server.
            language: Language code (zh, en, auto, etc.).
            diarization: Enable speaker identification.
        """
        self.server_url = server_url
        self.language = language
        self.diarization = diarization

        self._websocket: Optional[websockets.WebSocketClientProtocol] = None
        self._is_connected = False
        self._is_running = False
        self._receive_task: Optional[asyncio.Task] = None

        # Callback for caption events
        self._on_caption: Optional[Callable[[WLKCaptionEvent], None]] = None

        # Audio settings
        self.sample_rate = 16000
        self.channels = 1

    def on_caption(self, callback: Callable[[WLKCaptionEvent], None]):
        """Register a callback for caption events."""
        self._on_caption = callback

    async def start(self):
        """Start the client and connect to the server."""
        logger.info(f"Connecting to WhisperLiveKit server: {self.server_url}")

        try:
            self._websocket = await websockets.connect(
                self.server_url,
                close_timeout=10,
            )
            self._is_connected = True

            logger.info("WebSocket connected, starting receive loop...")

            # Start receiving messages immediately
            self._is_running = True
            self._receive_task = asyncio.create_task(self._receive_loop())

            # Wait for connection to stabilize
            await asyncio.sleep(0.5)

            logger.info("Connected to WhisperLiveKit server, ready to stream audio")

        except Exception as e:
            logger.error(f"Failed to connect to WhisperLiveKit: {e}")
            raise

    async def stop(self):
        """Stop the client and disconnect."""
        logger.info("Stopping WhisperLiveKit client")

        self._is_running = False

        if self._receive_task:
            self._receive_task.cancel()
            try:
                await self._receive_task
            except asyncio.CancelledError:
                pass

        if self._websocket:
            await self._websocket.close()

        self._is_connected = False
        logger.info("WhisperLiveKit client stopped")

    async def _receive_loop(self):
        """Receive and process messages from the server.

        Zoom-style logic:
        - buffer_transcription → send full text as partial (is_final=False)
          for in-place overwrite on screen (fast typing + auto-correction)
        - lines array grows → send new finalized line (is_final=True)
          to commit to history
        """
        message_count = 0
        previous_lines = []
        last_buffer = ""

        while self._is_running:
            try:
                message = await self._websocket.recv()

                if isinstance(message, bytes):
                    message_count += 1
                    if message_count <= 2:
                        logger.debug(f"Received binary message #{message_count}: {len(message)} bytes")
                    continue

                try:
                    data = json.loads(message)
                    logger.debug(f"Received JSON: {data}")

                    lines = data.get("lines", [])

                    # 1. Output newly finalized lines (lines that were finalized since the last message)
                    if len(lines) > len(previous_lines) and len(previous_lines) > 0:
                        finalized_idx = len(previous_lines) - 1
                        for i in range(finalized_idx, len(lines) - 1):
                            line_text = lines[i].get("text", "").strip()
                            speaker_id = lines[i].get("speaker", -2)
                            if line_text:
                                await self._handle_transcription_text(
                                    line_text, data, speaker_id, is_final=True
                                )
                        last_buffer = ""  # Reset buffer tracking after finalization

                    # 2. Extract active partial transcription
                    # WhisperLiveKit updates both buffer_transcription OR simply modifies the LAST line directly
                    buffer_text = data.get("buffer_transcription", "").strip()
                    if not buffer_text and len(lines) > 0:
                        buffer_text = lines[-1].get("text", "").strip()

                    if buffer_text and buffer_text != last_buffer:
                        last_buffer = buffer_text
                        speaker_id = lines[-1].get("speaker", -2) if len(lines) > 0 else -2
                        await self._handle_transcription_text(
                            buffer_text, data, speaker_id, is_final=False
                        )

                    previous_lines = lines

                except json.JSONDecodeError:
                    logger.debug(f"Received non-JSON text: {message[:100]}")

            except websockets.exceptions.ConnectionClosed as e:
                logger.warning(f"WebSocket connection closed: {e}")
                break
            except asyncio.CancelledError:
                logger.debug("Receive loop cancelled")
                break
            except Exception as e:
                logger.error(f"Error in receive loop: {e}")
                await asyncio.sleep(1)

    async def _handle_transcription_text(self, text: str, data: dict, speaker_id: int = -2, is_final: bool = True):
        """Handle transcription text from server."""
        if not text or len(text) < 1:
            return

        # Extract speaker if diarization enabled
        speaker = None
        if self.diarization:
            if speaker_id >= 0:
                speaker = f"Speaker {speaker_id}"
            else:
                speaker = f"Speaker {abs(speaker_id)}"

        # Create caption event
        event = WLKCaptionEvent(
            text=text,
            speaker=speaker,
            confidence=data.get("confidence", 0.0),
            language=data.get("language", self.language),
            is_final=is_final,
        )

        if is_final:
            logger.info(f"[WLK] [{speaker or 'Unknown'}] {text}")
        else:
            logger.debug(f"[WLK partial] {text}")

        # Trigger callback
        if self._on_caption:
            self._on_caption(event)

    async def _handle_transcription(self, data: dict):
        """Handle transcription message from server."""
        text = data.get("text", "").strip()

        if not text:
            return

        # Extract speaker if diarization enabled
        speaker = None
        if self.diarization:
            speaker = data.get("speaker", f"Speaker {data.get('speaker_id', '?')}")

        # Create caption event
        event = WLKCaptionEvent(
            text=text,
            speaker=speaker,
            confidence=data.get("confidence", 0.0),
            language=data.get("language", self.language),
            is_final=data.get("is_final", True),
        )

        logger.info(f"[WLK] [{speaker or 'Unknown'}] {text}")

        # Trigger callback
        if self._on_caption:
            self._on_caption(event)

    async def send_audio(self, audio_data: np.ndarray):
        """
        Send audio data to the server.

        Sends Float32 PCM bytes, matching the browser AudioWorklet format.

        Args:
            audio_data: Audio data as numpy array (int16 or float32).
        """
        if not self._is_connected:
            logger.warning("Not connected to WhisperLiveKit server")
            return

        try:
            # The wlk server with --pcm-input expects s16le (16-bit signed integer little-endian)
            if audio_data.dtype == np.float32 or audio_data.dtype == np.float64:
                # Clamp to [-1.0, 1.0] before converting
                audio_data = np.clip(audio_data, -1.0, 1.0)
                audio_data = (audio_data * 32767.0).astype(np.int16)
            elif audio_data.dtype != np.int16:
                # Fallback format conversion
                audio_data = audio_data.astype(np.int16)

            # Send as s16le bytes
            await self._websocket.send(audio_data.tobytes())

        except Exception as e:
            logger.error(f"Error sending audio: {e}")


class WhisperLiveKitStreamer:
    """
    Streams audio to WhisperLiveKit and receives real-time transcriptions.

    Combines audio capture with WLK client.
    """

    def __init__(
        self,
        server_url: str = "ws://localhost:8000/asr",
        language: str = "zh",
        diarization: bool = False,
        audio_device: Optional[str] = None,
        monitor_device: Optional[str] = None,
    ):
        """
        Initialize WhisperLiveKit streamer.

        Args:
            server_url: WebSocket URL of the WLK server.
            language: Language code.
            diarization: Enable speaker identification (requires NeMo).
            audio_device: Audio input device name. None = system default.
            monitor_device: Output device to forward captured audio for monitoring.
        """
        self.server_url = server_url
        self.language = language
        self.diarization = diarization
        self.audio_device = audio_device
        self.monitor_device = monitor_device

        self._client = WhisperLiveKitClient(
            server_url=server_url,
            language=language,
            diarization=diarization,
        )
        self._audio_capturer = None
        self._is_running = False
        self._is_muted = False
        self._stream_task: Optional[asyncio.Task] = None

    def on_caption(self, callback: Callable[[WLKCaptionEvent], None]):
        """Register a callback for caption events."""
        self._client.on_caption(callback)

    def mute(self):
        """Pause sending audio to WLK (prevents echo pollution)."""
        self._is_muted = True
        logger.info("[WLK] Audio stream MUTED (bot speaking)")

    def unmute(self):
        """Resume sending audio to WLK."""
        self._is_muted = False
        logger.info("[WLK] Audio stream UNMUTED")

    async def start(self):
        """Start streaming."""
        logger.info("Starting WhisperLiveKit streamer...")

        # Start audio capture
        from zoom_ai.audio_captions import AudioCapturer

        self._audio_capturer = AudioCapturer(
            sample_rate=16000, channels=1,
            device=self.audio_device,
            monitor_device=self.monitor_device,
        )
        self._audio_capturer.start()

        # Connect to WLK server
        await self._client.start()

        # Start streaming loop
        self._is_running = True
        self._stream_task = asyncio.create_task(self._stream_loop())

        logger.info("WhisperLiveKit streamer started")

    async def stop(self):
        """Stop streaming."""
        logger.info("Stopping WhisperLiveKit streamer")

        self._is_running = False

        if self._stream_task:
            self._stream_task.cancel()
            try:
                await self._stream_task
            except asyncio.CancelledError:
                pass

        await self._client.stop()

        if self._audio_capturer:
            self._audio_capturer.stop()

        logger.info("WhisperLiveKit streamer stopped")

    async def _stream_loop(self):
        """Stream audio to WLK server."""
        logger.info("Audio streaming loop started")

        chunk_duration_ms = 100  # 100ms chunks for smoother streaming
        chunk_count = 0
        sent_count = 0
        last_stats_time = asyncio.get_event_loop().time()

        while self._is_running:
            try:
                # CRITICAL: get_audio_chunk uses blocking queue.Queue.get().
                # Must run in a thread to avoid starving the asyncio event loop,
                # which would prevent _receive_loop from processing WLK responses.
                audio = await asyncio.to_thread(
                    self._audio_capturer.get_audio_chunk, chunk_duration_ms
                )

                if audio is not None and len(audio) > 0:
                    chunk_count += 1
                    energy = np.mean(np.abs(audio))

                    # Skip sending when muted (bot is speaking)
                    if self._is_muted:
                        # Still consume audio to keep the buffer drained
                        continue

                    # Send ALL audio to WLK (it has its own VAD)
                    await self._client.send_audio(audio)
                    sent_count += 1

                    # Log first 5 chunks for startup debugging
                    if sent_count <= 5:
                        logger.info(f"Sent audio chunk {sent_count}: {len(audio)} samples, energy={energy:.6f}")

                    # Periodic stats every 10 seconds
                    now = asyncio.get_event_loop().time()
                    if now - last_stats_time > 10:
                        logger.info(f"[Stream] chunks={chunk_count}, sent={sent_count}, last_energy={energy:.6f}")
                        last_stats_time = now

                else:
                    await asyncio.sleep(0.01)  # Only sleep when no audio available

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in stream loop: {e}")
                await asyncio.sleep(1)

        logger.info(f"Audio streaming loop stopped (chunks: {chunk_count}, sent: {sent_count})")


class WLKCaptionLogger:
    """Logger for WhisperLiveKit captions."""

    def __init__(self, output_file: Optional[str] = None):
        """
        Initialize logger.

        Args:
            output_file: Optional file path to log captions.
        """
        self.output_file = output_file
        self._captions: list[WLKCaptionEvent] = []

    def on_caption(self, event: WLKCaptionEvent):
        """Handle a caption event."""
        self._captions.append(event)

        timestamp = event.timestamp.strftime("%H:%M:%S")
        final_marker = "*" if not event.is_final else ""
        log_line = f"[{timestamp}] [{event.speaker or 'Unknown'}]{final_marker} {event.text}"

        # Print to console
        print(log_line)

        # Write to file
        if self.output_file:
            with open(self.output_file, "a", encoding="utf-8") as f:
                f.write(log_line + "\n")

    def get_all_captions(self) -> list[WLKCaptionEvent]:
        """Get all collected captions."""
        return self._captions.copy()

    def clear(self):
        """Clear collected captions."""
        self._captions.clear()


async def test_wlk_captions(
    server_url: str = "ws://localhost:8000/asr",
    language: str = "zh",
    duration: int = 60,
    output_file: Optional[str] = None,
    diarization: bool = False,
):
    """Test WhisperLiveKit captions."""
    logger.info("Testing WhisperLiveKit captions...")
    logger.info(f"Server: {server_url}")
    logger.info(f"Duration: {duration}s")
    logger.info(f"Language: {language}")
    logger.info(f"Diarization: {diarization}")

    streamer = WhisperLiveKitStreamer(
        server_url=server_url,
        language=language,
        diarization=diarization,
    )

    caption_logger = WLKCaptionLogger(output_file=output_file or "logs/wlk_captions.txt")
    streamer.on_caption(caption_logger.on_caption)

    try:
        await streamer.start()
        logger.info(f"Capturing for {duration} seconds...")

        await asyncio.sleep(duration)

        captions = caption_logger.get_all_captions()
        print(f"\nCaptured {len(captions)} captions")

        return 0

    except KeyboardInterrupt:
        print("\nTest interrupted")
        return 0
    except Exception as e:
        logger.error(f"Test failed: {e}")
        import traceback
        traceback.print_exc()
        return 1
    finally:
        await streamer.stop()


class WhisperLiveKitServer:
    """
    Manages a local WhisperLiveKit server process.
    """

    def __init__(
        self,
        model_size: str = "base",
        language: str = "zh",
        diarization: bool = False,
        host: str = "localhost",
        port: int = 8000,
    ):
        """
        Initialize server manager.

        Args:
            model_size: Whisper model size.
            language: Language code.
            diarization: Enable speaker identification (requires NeMo).
            host: Server host.
            port: Server port.
        """
        self.model_size = model_size
        self.language = language
        self.diarization = diarization
        self.host = host
        self.port = port

        self._process: Optional[asyncio.subprocess.Process] = None

    async def start(self):
        """Start the WLK server."""
        logger.info(f"Starting WhisperLiveKit server on {self.host}:{self.port}")
        logger.info(f"Command: wlk --model {self.model_size} --language {self.language} {'--diarization' if self.diarization else ''}")

        cmd = [
            "uv",
            "run",
            "wlk",
            "--model", self.model_size,
            "--language", self.language,
            "--host", self.host,
            "--port", str(self.port),
        ]

        if self.diarization:
            cmd.append("--diarization")

        try:
            self._process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            # Start a task to log server output
            asyncio.create_task(self._log_server_output())

            # Wait for server to start
            await asyncio.sleep(5)

            if self._process.returncode is not None:
                raise RuntimeError("WLK server failed to start")

            logger.info("WhisperLiveKit server started")

        except FileNotFoundError:
            logger.error("wlk command not found. Install with: pip install whisperlivekit")
            raise
        except Exception as e:
            logger.error(f"Failed to start WLK server: {e}")
            raise

    async def _log_server_output(self):
        """Log server output for debugging."""
        try:
            while self._process and self._process.returncode is None:
                line = await self._process.stdout.readline()
                if not line:
                    break
                line = line.decode().strip()
                if line:
                    logger.info(f"[WLK Server] {line}")
        except Exception as e:
            logger.debug(f"Server logging error: {e}")

    async def stop(self):
        """Stop the WLK server."""
        if self._process:
            self._process.terminate()
            await self._process.wait()
            self._process = None
            logger.info("WhisperLiveKit server stopped")

    @property
    def websocket_url(self) -> str:
        """Get the WebSocket URL for the server."""
        return f"ws://{self.host}:{self.port}/asr"


async def test_wlk_with_server(
    model_size: str = "base",
    language: str = "zh",
    duration: int = 60,
    diarization: bool = False,
):
    """Test WLK with auto-started server."""
    server = WhisperLiveKitServer(
        model_size=model_size,
        language=language,
        diarization=diarization,
    )

    try:
        await server.start()

        streamer = WhisperLiveKitStreamer(
            server_url=server.websocket_url,
            language=language,
            diarization=diarization,
        )

        caption_logger = WLKCaptionLogger(output_file="logs/wlk_captions.txt")
        streamer.on_caption(caption_logger.on_caption)

        await streamer.start()
        logger.info(f"Capturing for {duration} seconds...")

        await asyncio.sleep(duration)

        captions = caption_logger.get_all_captions()
        print(f"\nCaptured {len(captions)} captions")

        return 0

    except KeyboardInterrupt:
        print("\nTest interrupted")
        return 0
    except Exception as e:
        logger.error(f"Test failed: {e}")
        import traceback
        traceback.print_exc()
        return 1
    finally:
        await streamer.stop()
        await server.stop()


if __name__ == "__main__":
    import sys

    # Test with existing server
    if len(sys.argv) > 1 and sys.argv[1] == "--server":
        model = sys.argv[2] if len(sys.argv) > 2 else "base"
        duration = int(sys.argv[3]) if len(sys.argv) > 3 else 60
        asyncio.run(test_wlk_with_server(model_size=model, duration=duration))
    else:
        # Connect to existing server
        url = sys.argv[1] if len(sys.argv) > 1 else "ws://localhost:8000/asr"
        duration = int(sys.argv[2]) if len(sys.argv) > 2 else 60
        asyncio.run(test_wlk_captions(server_url=url, duration=duration))
