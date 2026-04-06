"""
Zero-latency streaming TTS using Piper ONNX.
"""

import json
from pathlib import Path
from typing import AsyncGenerator

from loguru import logger
from piper import PiperVoice

class PiperStreamer:
    """Piper TTS Engine for real-time text-to-speech."""

    def __init__(self, model_path: str):
        self.model_path = Path(model_path)
        self.config_path = Path(str(self.model_path) + ".json")
        
        if not self.model_path.exists():
            raise FileNotFoundError(f"Piper model not found: {self.model_path}")
        if not self.config_path.exists():
            raise FileNotFoundError(f"Piper config not found: {self.config_path}")
            
        logger.info(f"[PiperTTS] Loading model from {self.model_path}")
        self.voice = PiperVoice.load(str(self.model_path), config_path=str(self.config_path))
        
        # Determine sample rate from config
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                config = json.load(f)
                self.sample_rate = config.get("audio", {}).get("sample_rate", 22050)
        except Exception as e:
            logger.warning(f"[PiperTTS] Could not read sample rate from config, defaulting to 22050: {e}")
            self.sample_rate = 22050
            
        logger.info(f"[PiperTTS] Model loaded successfully. Sample rate: {self.sample_rate}Hz")

    def synthesize_stream(self, text: str, length_scale: float = 0.85) -> bytes:
        """
        Synthesize text entirely to a raw PCM bytes object.
        length_scale < 1.0 = faster speech. 0.85 ≈ 15% faster than default.
        """
        if not text.strip():
            return b""
            
        pcm_data = bytearray()
        try:
            for audio_chunk in self.voice.synthesize(text, length_scale=length_scale):
                pcm_data.extend(audio_chunk.audio_int16_bytes)
        except Exception as e:
            logger.error(f"[PiperTTS] Synthesis error: {e}")
            
        return pcm_data
        
    def synthesize_wav(self, text: str) -> bytes:
        """
        Synthesize text to complete WAV file bytes (in-memory).
        """
        import io
        import wave
        
        if not text.strip():
            return b""
            
        with io.BytesIO() as wav_io:
            with wave.open(wav_io, 'wb') as wav_file:
                # PiperVoice actually provides synthesize_wav which writes to wave.Wave_write
                self.voice.synthesize_wav(text, wav_file)
            return wav_io.getvalue()

