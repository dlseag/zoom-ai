"""
Audio-based Caption Reader using Whisper

Captures system audio and transcribes using OpenAI Whisper.
"""

import asyncio
import queue
import threading
from typing import Optional, Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
from loguru import logger


@dataclass
class AudioCaptionEvent:
    """A caption event from audio transcription."""
    text: str
    confidence: float = 0.0
    timestamp: datetime = None
    language: str = "zh"

    def __post_init__(self):
        if self.timestamp is None:
            self.timestamp = datetime.now()


class AudioCapturer:
    """Captures system audio using sounddevice or pyaudio."""

    def __init__(self, sample_rate: int = 16000, channels: int = 1, device: Optional[str] = None, monitor_device: Optional[str] = None, gain: float = 1.0):
        """
        Initialize audio capturer.

        Args:
            sample_rate: Audio sample rate (16kHz for Whisper).
            channels: Number of audio channels (1=mono).
            device: Audio input device name or index. None = system default.
            monitor_device: Output device name to forward captured audio for monitoring.
            gain: Audio amplification factor. Virtual devices like BlackHole
                  deliver very weak signals; use 20-50 to boost.
        """
        self.sample_rate = sample_rate
        self.channels = channels
        self.device = device
        self.monitor_device = monitor_device
        self.gain = gain
        self.is_recording = False
        self.audio_queue: queue.Queue[np.ndarray] = queue.Queue()
        self.stream = None
        self._monitor_stream = None

    def _resolve_device_id(self, sd, device_name: Optional[str], direction: str = 'input'):
        """Resolve device name to device index."""
        if device_name is None or isinstance(device_name, int):
            return device_name

        devs = sd.query_devices()
        for i, d in enumerate(devs):
            if device_name.lower() in d['name'].lower():
                if direction == 'input' and d['max_input_channels'] > 0:
                    return i
                elif direction == 'output' and d['max_output_channels'] > 0:
                    return i

        logger.warning(f"Audio device '{device_name}' not found for {direction}, using default")
        return None

    def start(self):
        """Start audio capture."""
        try:
            import sounddevice as sd

            self.is_recording = True

            # Resolve input device
            device_id = self._resolve_device_id(sd, self.device, 'input')

            # Monitor mode: use sd.Stream full-duplex at 48kHz (native BlackHole rate)
            # This is the ONLY method proven to work with BlackHole + Zoom on macOS.
            # sd.InputStream at 16kHz fails to capture audio from BlackHole.
            monitor_id = None
            if self.monitor_device:
                monitor_id = self._resolve_device_id(sd, self.monitor_device, 'output')

            # Auto-detect BlackHole: must use 48kHz native rate on macOS
            # sd.InputStream at 16kHz fails to capture audio from BlackHole.
            input_dev_info = sd.query_devices(device_id or sd.default.device[0])
            is_virtual_device = 'blackhole' in input_dev_info['name'].lower()

            if monitor_id is not None:
                # Full-duplex mode: capture at 48kHz + forward to speakers
                monitor_dev = sd.query_devices(monitor_id)
                logger.info(f"Audio capture (full-duplex 48kHz): '{input_dev_info['name']}' → '{monitor_dev['name']}'")

                native_rate = 48000
                native_blocksize = 4800  # 100ms at 48kHz
                downsample_ratio = native_rate // self.sample_rate  # 48000/16000 = 3

                def duplex_callback(indata, outdata, frames, time_info, status):
                    """Full-duplex callback: capture + forward to speakers."""
                    if status:
                        logger.warning(f"Audio duplex status: {status}")

                    # Forward audio to speakers (outdata = monitor output)
                    outdata[:] = indata

                    # Downsample 48kHz → 16kHz for Whisper
                    mono = indata[:, 0].copy().astype(np.float32)
                    n = len(mono) // downsample_ratio * downsample_ratio
                    downsampled = mono[:n].reshape(-1, downsample_ratio).mean(axis=1).astype(np.float32)
                    self.audio_queue.put(downsampled)

                self.stream = sd.Stream(
                    device=(device_id, monitor_id),
                    samplerate=native_rate,
                    channels=2,
                    dtype=np.float32,
                    callback=duplex_callback,
                    blocksize=native_blocksize,
                )
                self.stream.start()
                logger.info(f"Audio capture started: {native_rate}Hz (downsampling to {self.sample_rate}Hz)")

            elif is_virtual_device:
                # BlackHole detected without monitor: use 48kHz InputStream + software downsampling
                # CRITICAL: must open with channels=2 matching BlackHole's native config.
                # Opening with channels=1 causes CoreAudio to deliver near-silence.
                native_rate = 48000
                native_channels = 2  # Must match BlackHole 2ch
                native_blocksize = 4800  # 100ms at 48kHz
                downsample_ratio = native_rate // self.sample_rate  # 3

                logger.info(f"Virtual audio device detected: '{input_dev_info['name']}', using {native_rate}Hz, {native_channels}ch")

                def virtual_callback(indata, frames, time_info, status):
                    """Capture at 48kHz stereo, extract mono, and downsample to 16kHz."""
                    if status:
                        logger.warning(f"Audio virtual status: {status}")
                    # Combine all channels into mono to avoid missing audio on a specific channel
                    # CRITICAL: Zoom output to BlackHole is extremely quiet. Multiply by 30x to boost signal
                    # and clip to prevent audio distortion/overflow.
                    mono = indata.mean(axis=1).astype(np.float32) * 30.0
                    mono = np.clip(mono, -1.0, 1.0)
                    
                    n = len(mono) // downsample_ratio * downsample_ratio
                    downsampled = mono[:n].reshape(-1, downsample_ratio).mean(axis=1).astype(np.float32)
                    self.audio_queue.put(downsampled)

                self.stream = sd.InputStream(
                    device=device_id,
                    samplerate=native_rate,
                    channels=native_channels,
                    dtype=np.float32,
                    callback=virtual_callback,
                    blocksize=native_blocksize,
                )
                self.stream.start()
                logger.info(f"Audio capture started: {native_rate}Hz → {self.sample_rate}Hz, device: '{input_dev_info['name']}'")

            else:
                # Standard mode: physical mic, use 16kHz directly
                def audio_callback(indata, frames, time, status):
                    """Callback for audio stream."""
                    if status:
                        logger.warning(f"Audio callback status: {status}")
                    audio_data = indata[:, 0].copy().astype(np.float32)
                    self.audio_queue.put(audio_data)

                self.stream = sd.InputStream(
                    device=device_id,
                    samplerate=self.sample_rate,
                    channels=self.channels,
                    dtype=np.float32,
                    callback=audio_callback,
                    blocksize=1600,  # 100ms at 16kHz
                )
                self.stream.start()
                logger.info(f"Audio capture started: {self.sample_rate}Hz, device: '{input_dev_info['name']}'")

        except ImportError:
            # Fallback to pyaudio
            self._start_pyaudio()

    def _start_pyaudio(self):
        """Start with pyaudio fallback."""
        import pyaudio

        self.is_recording = True

        p = pyaudio.PyAudio()

        def audio_callback(in_data, frame_count, time_info, status):
            """Callback for pyaudio stream."""
            audio_data = np.frombuffer(in_data, dtype=np.int16).astype(np.float32) / 32768.0
            self.audio_queue.put(audio_data)
            return (in_data, pyaudio.paContinue)

        self.stream = p.open(
            format=pyaudio.paInt16,
            channels=self.channels,
            rate=self.sample_rate,
            input=True,
            stream_callback=audio_callback,
            frames_per_buffer=1600,
        )

        self.stream.start_stream()
        logger.info(f"Audio capture started (pyaudio): {self.sample_rate}Hz")

    def _monitor_loop(self):
        """Thread loop to write audio to monitor output stream."""
        while self.is_recording:
            try:
                data = self._monitor_queue.get(timeout=0.1)
                if self._monitor_stream is not None:
                    self._monitor_stream.write(data)
            except queue.Empty:
                continue
            except Exception as e:
                logger.debug(f"Monitor write error: {e}")

    def stop(self):
        """Stop audio capture."""
        self.is_recording = False

        if self.stream:
            if hasattr(self.stream, 'stop'):
                self.stream.stop()
            if hasattr(self.stream, 'close'):
                self.stream.close()

        if self._monitor_stream:
            try:
                self._monitor_stream.stop()
                self._monitor_stream.close()
            except Exception:
                pass
            self._monitor_stream = None

        logger.info("Audio capture stopped")

    def get_audio_chunk(self, duration_ms: int = 5000) -> Optional[np.ndarray]:
        """
        Get audio chunk of specified duration.

        Args:
            duration_ms: Duration in milliseconds.

        Returns:
            Audio data as numpy array or None.
        """
        samples_needed = int(self.sample_rate * duration_ms / 1000)
        chunks = []

        while len(chunks) * 1600 < samples_needed:
            try:
                chunk = self.audio_queue.get(timeout=0.1)
                chunks.append(chunk)
            except queue.Empty:
                if not self.is_recording:
                    break

        if not chunks:
            return None

        return np.concatenate(chunks)[:samples_needed]


class WhisperTranscriber:
    """Transcribes audio using OpenAI Whisper."""

    def __init__(
        self,
        model_size: str = "base",
        device: str = "cpu",
        language: str = "zh",
    ):
        """
        Initialize Whisper transcriber.

        Args:
            model_size: Model size (tiny, base, small, medium, large).
            device: Device to run on (cpu, cuda, mps).
            language: Language code (zh, en, etc.).
        """
        self.model_size = model_size
        self.device = device
        self.language = language
        self.model = None

    def load_model(self):
        """Load Whisper model."""
        import whisper

        logger.info(f"Loading Whisper model: {self.model_size}")

        self.model = whisper.load_model(
            self.model_size,
            device=self.device,
        )

        logger.info("Whisper model loaded")

    def transcribe(self, audio: np.ndarray) -> AudioCaptionEvent:
        """
        Transcribe audio array.

        Args:
            audio: Audio data as numpy array (float32, normalized).

        Returns:
            Caption event with transcribed text.
        """
        if self.model is None:
            self.load_model()

        # Ensure audio is float32 and normalized
        if audio.dtype != np.float32:
            audio = audio.astype(np.float32)

        # Normalize if needed
        if np.abs(audio).max() > 1.0:
            audio = audio / 32768.0

        # Transcribe
        result = self.model.transcribe(
            audio,
            language=self.language,
            fp16=False,  # Use fp32 for compatibility
        )

        # Get full text
        text = result.get("text", "").strip()

        # Calculate average confidence
        segments = result.get("segments", [])
        confidence = 0.0
        if segments:
            confidence = sum(s.get("avg_logprob", 0) for s in segments) / len(segments)
            # Convert logprob to confidence (rough approximation)
            confidence = max(0, min(1, (confidence + 2) / 4))

        return AudioCaptionEvent(
            text=text,
            confidence=confidence,
            language=self.language,
        )


class AudioCaptionReader:
    """
    Reads captions by capturing audio and transcribing with Whisper.

    This is an alternative to DOM-based caption reading.
    """

    def __init__(
        self,
        model_size: str = "base",
        device: str = "cpu",
        language: str = "zh",
        chunk_duration_ms: int = 5000,
    ):
        """
        Initialize audio caption reader.

        Args:
            model_size: Whisper model size (tiny, base, small, medium, large).
            device: Device to run on (cpu, cuda, mps).
            language: Language code (zh, en, auto for auto-detect).
            chunk_duration_ms: Audio chunk duration in milliseconds.
        """
        self.chunk_duration_ms = chunk_duration_ms
        self.language = language

        self._capturer = AudioCapturer(sample_rate=16000, channels=1)
        self._transcriber = WhisperTranscriber(
            model_size=model_size,
            device=device,
            language=None if language == "auto" else language,
        )

        self._is_running = False
        self._transcribe_task: Optional[asyncio.Task] = None
        self._on_caption: Optional[Callable[[AudioCaptionEvent], None]] = None

    def on_caption(self, callback: Callable[[AudioCaptionEvent], None]):
        """Register a callback for caption events."""
        self._on_caption = callback

    async def start(self):
        """Start the audio caption reader."""
        logger.info("Starting audio caption reader...")

        # Load Whisper model
        self._transcriber.load_model()

        # Start audio capture
        self._capturer.start()

        # Start transcription loop
        self._is_running = True
        self._transcribe_task = asyncio.create_task(self._transcribe_loop())

        logger.info("Audio caption reader started")

    async def stop(self):
        """Stop the audio caption reader."""
        logger.info("Stopping audio caption reader...")

        self._is_running = False

        if self._transcribe_task:
            self._transcribe_task.cancel()
            try:
                await self._transcribe_task
            except asyncio.CancelledError:
                pass

        self._capturer.stop()

        logger.info("Audio caption reader stopped")

    async def _transcribe_loop(self):
        """Main transcription loop."""
        logger.info("Transcription loop started")

        while self._is_running:
            try:
                # Get audio chunk
                audio = self._capturer.get_audio_chunk(self.chunk_duration_ms)

                if audio is None or len(audio) < 1000:
                    await asyncio.sleep(0.1)
                    continue

                # Check if audio has content (energy threshold)
                energy = np.mean(np.abs(audio))
                if energy < 0.001:  # Silence threshold
                    if energy > 0:
                        logger.debug(f"Audio too quiet: {energy}")
                    await asyncio.sleep(0.1)
                    continue

                logger.debug(f"Transcribing audio chunk: {len(audio)} samples, energy: {energy}")

                # Run transcription in thread to avoid blocking
                loop = asyncio.get_event_loop()

                def transcribe():
                    return self._transcriber.transcribe(audio)

                event = await loop.run_in_executor(None, transcribe)

                # Filter empty or very short results
                if event.text and len(event.text) > 1:
                    logger.info(f"Transcription: {event.text}")

                    # Trigger callback
                    if self._on_caption:
                        logger.debug(f"Triggering callback with: {event.text[:30]}...")
                        self._on_caption(event)
                    else:
                        logger.warning("No callback registered!")
                else:
                    logger.debug("No transcription result")

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in transcription loop: {e}")
                await asyncio.sleep(1)

        logger.info("Transcription loop stopped")


class AudioCaptionLogger:
    """Logger for audio captions."""

    def __init__(self, output_file: Optional[str] = None):
        """
        Initialize logger.

        Args:
            output_file: Optional file path to log captions.
        """
        self.output_file = output_file
        self._captions: list[AudioCaptionEvent] = []

    def on_caption(self, event: AudioCaptionEvent):
        """Handle a caption event."""
        self._captions.append(event)

        timestamp = event.timestamp.strftime("%H:%M:%S")
        conf_pct = int(event.confidence * 100) if event.confidence > 0 else "?"
        log_line = f"[{timestamp}] [{event.language}] ({conf_pct}%) {event.text}"

        # Print to console
        print(log_line)

        # Write to file
        if self.output_file:
            with open(self.output_file, "a", encoding="utf-8") as f:
                f.write(log_line + "\n")

    def get_all_captions(self) -> list[AudioCaptionEvent]:
        """Get all collected captions."""
        return self._captions.copy()

    def clear(self):
        """Clear collected captions."""
        self._captions.clear()


async def test_audio_captions(
    model_size: str = "base",
    duration: int = 60,
    output_file: Optional[str] = None,
    language: str = "zh",
):
    """Test audio caption reader."""
    logger.info("Testing audio caption reader...")
    logger.info(f"Model: {model_size}, Duration: {duration}s, Language: {language}")

    reader = AudioCaptionReader(
        model_size=model_size,
        language=language,
    )

    logger = AudioCaptionLogger(output_file=output_file or "logs/audio_captions.txt")
    reader.on_caption(logger.on_caption)

    try:
        await reader.start()
        logger.info(f"Capturing for {duration} seconds...")
        await asyncio.sleep(duration)

        captions = logger.get_all_captions()
        print(f"\nCaptured {len(captions)} captions")

        return 0

    except KeyboardInterrupt:
        print("\nTest interrupted")
        return 0
    except Exception as e:
        logger.error(f"Test failed: {e}")
        return 1
    finally:
        await reader.stop()


if __name__ == "__main__":
    import sys

    # Get model size from args
    model = sys.argv[1] if len(sys.argv) > 1 else "base"
    duration = int(sys.argv[2]) if len(sys.argv) > 2 else 60

    asyncio.run(test_audio_captions(model_size=model, duration=duration))
