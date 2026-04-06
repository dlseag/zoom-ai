"""
Deepgram real-time Speech-to-Text client.

Replaces WhisperLiveKit with Deepgram's native streaming API.
Key advantages: <300ms latency, built-in endpointing/VAD, stable interim results.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, List, Optional

import numpy as np
from loguru import logger

from zoom_ai.wlk_captions import WLKCaptionEvent  # Reuse same event type


class DeepgramStreamer:
    """
    Real-time audio → Deepgram streaming STT.

    Drop-in replacement for WhisperLiveKitStreamer.
    Emits WLKCaptionEvent via on_caption() callbacks.
    """

    def __init__(
        self,
        api_key: str,
        language: str = "en",
        model: str = "nova-2",
        audio_device: Optional[str] = None,
        monitor_device: Optional[str] = None,
        endpointing_ms: int = 300,
        keywords: Optional[list[str]] = None,
    ):
        self.api_key = api_key
        self.language = language
        self.model = model
        self.audio_device = audio_device
        self.monitor_device = monitor_device
        self.endpointing_ms = endpointing_ms
        # Keywords with optional boost factor (e.g. "Penny:5"). Deepgram uses
        # these to bias recognition towards specific words, reducing misreads.
        self.keywords = keywords or []

        self._callbacks: List[Callable] = []
        self._audio_capturer = None
        self._is_running = False
        self._is_muted = False
        self._stream_task: Optional[asyncio.Task] = None
        self._dg_connection = None

    def on_caption(self, callback: Callable[[WLKCaptionEvent], None]):
        """Register callback for caption events."""
        self._callbacks.append(callback)

    def mute(self):
        """Pause sending audio (bot is speaking)."""
        self._is_muted = True
        logger.info("[Deepgram] Audio stream MUTED (bot speaking)")

    def unmute(self):
        """Resume sending audio."""
        self._is_muted = False
        logger.info("[Deepgram] Audio stream UNMUTED")

    def _emit(self, event: WLKCaptionEvent):
        """Emit caption event to all listeners."""
        for cb in self._callbacks:
            try:
                cb(event)
            except Exception as e:
                logger.error(f"[Deepgram] Callback error: {e}")

    async def start(self):
        """Start audio capture and Deepgram connection."""
        logger.info("Starting Deepgram streamer...")

        from deepgram import (
            DeepgramClient,
            LiveTranscriptionEvents,
            LiveOptions,
        )

        # Audio capture
        from zoom_ai.audio_captions import AudioCapturer

        self._audio_capturer = AudioCapturer(
            sample_rate=16000,
            channels=1,
            device=self.audio_device,
            monitor_device=self.monitor_device,
        )
        self._audio_capturer.start()

        # Deepgram client
        self._dg_client = DeepgramClient(self.api_key)
        self._dg_connection = self._dg_client.listen.asyncwebsocket.v("1")

        # Event handlers
        async def on_message(ws, result, **kwargs):
            try:
                alt = result.channel.alternatives[0]
                sentence = alt.transcript
                if not sentence:
                    return

                is_final = result.is_final
                confidence = alt.confidence or 0.0

                # Extract dominant speaker from word-level diarization metadata.
                # Deepgram returns speaker as an integer per word; we pick the most
                # frequent speaker across all words in this utterance.
                speaker = "Speaker_0"
                words = getattr(alt, "words", None)
                if words:
                    speaker_counts: dict[int, int] = {}
                    for w in words:
                        sid = getattr(w, "speaker", None)
                        if sid is not None:
                            speaker_counts[sid] = speaker_counts.get(sid, 0) + 1
                    if speaker_counts:
                        dominant = max(speaker_counts, key=speaker_counts.get)
                        speaker = f"Speaker_{dominant}"

                event = WLKCaptionEvent(
                    text=sentence,
                    speaker=speaker,
                    confidence=confidence,
                    language=self.language,
                    is_final=is_final,
                )

                if is_final:
                    logger.info(f"[Deepgram] ✅ FINAL [{speaker}]: {sentence}")
                else:
                    logger.debug(f"[Deepgram] interim [{speaker}]: {sentence}")

                self._emit(event)

            except Exception as e:
                logger.error(f"[Deepgram] Message parse error: {e}")

        async def on_error(ws, error, **kwargs):
            logger.error(f"[Deepgram] Error: {error}")

        async def on_close(ws, close, **kwargs):
            logger.info("[Deepgram] Connection closed")

        async def on_open(ws, open, **kwargs):
            logger.info("[Deepgram] Connection opened")

        self._dg_connection.on(LiveTranscriptionEvents.Transcript, on_message)
        self._dg_connection.on(LiveTranscriptionEvents.Error, on_error)
        self._dg_connection.on(LiveTranscriptionEvents.Close, on_close)
        self._dg_connection.on(LiveTranscriptionEvents.Open, on_open)

        # Connect with options
        options = LiveOptions(
            model=self.model,
            language=self.language,
            smart_format=True,
            interim_results=True,
            utterance_end_ms="1000",
            vad_events=True,
            endpointing=self.endpointing_ms,
            encoding="linear16",
            sample_rate=16000,
            channels=1,
            diarize=True,           # Enable speaker diarization
            keywords=self.keywords, # Boost recognition for bot name & wake words
        )
        if self.keywords:
            logger.info(f"[Deepgram] Keyword boosting: {self.keywords}")

        connected = await self._dg_connection.start(options)
        if not connected:
            logger.error("[Deepgram] Failed to connect!")
            return

        self._is_running = True

        # Start audio streaming loop
        self._stream_task = asyncio.create_task(self._stream_loop())

        logger.info("Deepgram streamer started")

    async def stop(self):
        """Stop streaming."""
        logger.info("Stopping Deepgram streamer")
        self._is_running = False

        if self._stream_task:
            self._stream_task.cancel()
            try:
                await self._stream_task
            except asyncio.CancelledError:
                pass

        if self._dg_connection:
            await self._dg_connection.finish()

        if self._audio_capturer:
            self._audio_capturer.stop()

        logger.info("Deepgram streamer stopped")

    async def _stream_loop(self):
        """Stream audio chunks to Deepgram."""
        logger.info("[Deepgram] Audio streaming loop started")

        chunk_duration_ms = 100  # 100ms chunks
        chunk_count = 0
        sent_count = 0
        last_stats_time = asyncio.get_event_loop().time()

        while self._is_running:
            try:
                audio = await asyncio.to_thread(
                    self._audio_capturer.get_audio_chunk, chunk_duration_ms
                )

                if audio is not None and len(audio) > 0:
                    chunk_count += 1
                    energy = np.mean(np.abs(audio))

                    if self._is_muted:
                        continue

                    # Convert float32 [-1,1] to int16 PCM bytes
                    pcm_data = (audio * 32767).astype(np.int16).tobytes()
                    await self._dg_connection.send(pcm_data)
                    sent_count += 1

                    if sent_count <= 5:
                        logger.info(
                            f"[Deepgram] Sent chunk {sent_count}: "
                            f"{len(audio)} samples, energy={energy:.6f}"
                        )

                    now = asyncio.get_event_loop().time()
                    if now - last_stats_time > 10:
                        logger.info(
                            f"[Deepgram] chunks={chunk_count}, sent={sent_count}, "
                            f"last_energy={energy:.6f}"
                        )
                        last_stats_time = now

                else:
                    await asyncio.sleep(0.01)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[Deepgram] Stream error: {e}")
                await asyncio.sleep(1)

        logger.info(
            f"[Deepgram] Audio loop stopped (chunks: {chunk_count}, sent: {sent_count})"
        )
