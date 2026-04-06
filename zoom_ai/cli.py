"""
Command-line interface for Zoom AI.
"""

import argparse
import asyncio
import sys

from loguru import logger

from zoom_ai.bot import ZoomBot, MultiInstanceBotManager
from zoom_ai.camera import VirtualCamera
from zoom_ai.captions import ZoomCaptionsReader, CaptionsLogger, CaptionEvent
from zoom_ai.config import settings, setup_logging


def setup_parser() -> argparse.ArgumentParser:
    """Setup CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="zoom-ai",
        description="Zoom AI Virtual Avatar Meeting Assistant",
    )

    # Subcommands
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # Start command
    start_parser = subparsers.add_parser("start", help="Start the bot")
    start_parser.add_argument(
        "--meeting-id", "-m",
        help="Zoom meeting ID",
    )
    start_parser.add_argument(
        "--meeting-password", "-p",
        help="Zoom meeting password",
    )
    start_parser.add_argument(
        "--bot-name", "-n",
        help="Bot display name",
    )
    start_parser.add_argument(
        "--device", "-d",
        help="Virtual camera device (e.g., /dev/video0)",
    )
    start_parser.add_argument(
        "--instances", "-i",
        type=int,
        default=1,
        help="Number of bot instances to run",
    )

    # Camera test command
    camera_parser = subparsers.add_parser("test-camera", help="Test virtual camera")
    camera_parser.add_argument(
        "--device", "-d",
        default="/dev/video0",
        help="Virtual camera device to test",
    )

    # TTS test command
    tts_parser = subparsers.add_parser("test-tts", help="Test TTS")
    tts_parser.add_argument(
        "--text", "-t",
        default="Hello, this is a test of the Zoom AI text-to-speech system.",
        help="Text to synthesize",
    )

    # Avatar test command
    avatar_parser = subparsers.add_parser("test-avatar", help="Test avatar rendering")
    avatar_parser.add_argument(
        "--duration",
        type=int,
        default=10,
        help="Test duration in seconds",
    )

    # Captions test command
    captions_parser = subparsers.add_parser("test-captions", help="Test captions reader")
    captions_parser.add_argument(
        "--meeting-id", "-m",
        required=True,
        help="Zoom meeting ID",
    )
    captions_parser.add_argument(
        "--meeting-password", "-p",
        help="Zoom meeting password",
    )
    captions_parser.add_argument(
        "--duration", "-d",
        type=int,
        default=60,
        help="Duration to capture captions (seconds)",
    )
    captions_parser.add_argument(
        "--output", "-o",
        help="Output file for captions",
    )
    captions_parser.add_argument(
        "--headless",
        action="store_true",
        help="Run browser in headless mode (no visible window)",
    )
    captions_parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug logging to see all captured text",
    )

    # Audio captions test command (Whisper)
    audio_captions_parser = subparsers.add_parser("test-audio-captions", help="Test audio captions with Whisper")
    audio_captions_parser.add_argument(
        "--model", "-m",
        default="base",
        choices=["tiny", "base", "small", "medium", "large"],
        help="Whisper model size (default: base)",
    )
    audio_captions_parser.add_argument(
        "--duration", "-d",
        type=int,
        default=60,
        help="Duration to capture captions (seconds)",
    )
    audio_captions_parser.add_argument(
        "--language", "-l",
        default="zh",
        help="Language code (zh, en, auto, etc.)",
    )
    audio_captions_parser.add_argument(
        "--output", "-o",
        help="Output file for captions",
    )

    # WhisperLiveKit test command
    wlk_parser = subparsers.add_parser("test-wlk", help="Test WhisperLiveKit streaming captions")
    wlk_parser.add_argument(
        "--server-url", "-s",
        default="ws://localhost:8000/asr",
        help="WhisperLiveKit server WebSocket URL",
    )
    wlk_parser.add_argument(
        "--model", "-m",
        default="base",
        choices=["tiny", "base", "small", "medium", "large-v3"],
        help="WLK model size (for auto-start server)",
    )
    wlk_parser.add_argument(
        "--duration", "-d",
        type=int,
        default=60,
        help="Duration to capture captions (seconds)",
    )
    wlk_parser.add_argument(
        "--language", "-l",
        default="zh",
        help="Language code (zh, en, auto, etc.)",
    )
    wlk_parser.add_argument(
        "--output", "-o",
        help="Output file for captions",
    )
    wlk_parser.add_argument(
        "--auto-server",
        action="store_true",
        help="Automatically start WLK server",
    )
    wlk_parser.add_argument(
        "--diarization",
        action="store_true",
        help="Enable speaker identification (requires NeMo)",
    )

    # WLK + Camera integration test command
    wlk_cam_parser = subparsers.add_parser("test-wlk-camera", help="Test WLK + Virtual Camera integration with speaker overlay")
    wlk_cam_parser.add_argument(
        "--server-url", "-s",
        default="ws://localhost:8000/asr",
        help="WhisperLiveKit server WebSocket URL",
    )
    wlk_cam_parser.add_argument(
        "--duration", "-d",
        type=int,
        default=60,
        help="Duration to run the test (seconds)",
    )
    wlk_cam_parser.add_argument(
        "--language", "-l",
        default="zh",
        help="Language code (zh, en, auto, etc.)",
    )
    wlk_cam_parser.add_argument(
        "--diarization",
        action="store_true",
        help="Enable speaker identification (requires NeMo)",
    )
    wlk_cam_parser.add_argument(
        "--device",
        help="Virtual camera device (default: auto-detect)",
    )

    # Enhanced WLK + Camera test command (with Chinese support)
    wlk_enhanced_parser = subparsers.add_parser("test-wlk-enhanced", help="Test Enhanced WLK + Virtual Camera with Chinese support and multiple styles")
    wlk_enhanced_parser.add_argument(
        "--server-url", "-s",
        default="ws://localhost:8000/asr",
        help="WhisperLiveKit server WebSocket URL",
    )
    wlk_enhanced_parser.add_argument(
        "--duration", "-d",
        type=int,
        default=60,
        help="Duration to run the test (seconds)",
    )
    wlk_enhanced_parser.add_argument(
        "--language", "-l",
        default="zh",
        help="Language code (zh, en, auto, etc.)",
    )
    wlk_enhanced_parser.add_argument(
        "--style",
        choices=["modern", "chat", "karaoke", "subtitle"],
        default="modern",
        help="Caption display style (default: modern)",
    )
    wlk_enhanced_parser.add_argument(
        "--diarization",
        action="store_true",
        default=True,
        help="Enable speaker identification (default: True)",
    )
    wlk_enhanced_parser.add_argument(
        "--no-diarization",
        action="store_true",
        help="Disable speaker identification",
    )

    # TalkingHead avatar server command
    th_server_parser = subparsers.add_parser("start-avatar-server", help="Start TalkingHead 3D avatar WebSocket server for OBS Browser Source")
    th_server_parser.add_argument(
        "--port", "-p",
        type=int,
        default=8765,
        help="WebSocket server port (default: 8765)",
    )
    th_server_parser.add_argument(
        "--voice",
        default="zh-CN-XiaoxiaoNeural",
        help="TTS voice name (default: zh-CN-XiaoxiaoNeural)",
    )

    # TalkingHead test command
    th_test_parser = subparsers.add_parser("test-talking-head", help="Test TalkingHead 3D avatar with sample TTS speech")
    th_test_parser.add_argument(
        "--port", "-p",
        type=int,
        default=8765,
        help="WebSocket server port (default: 8765)",
    )
    th_test_parser.add_argument(
        "--text", "-t",
        default="你好，我是你的AI助手。很高兴见到你！",
        help="Text to speak for testing",
    )
    th_test_parser.add_argument(
        "--voice",
        default="zh-CN-XiaoxiaoNeural",
        help="TTS voice name",
    )
    th_test_parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Don't auto-open browser",
    )

    # Interactive avatar command
    interactive_parser = subparsers.add_parser("start-interactive", help="Start the fully interactive AI assistant (Listening + Thinking + Avatar).")
    interactive_parser.add_argument("--host", default="0.0.0.0", help="Host to bind WebSocket server.")
    interactive_parser.add_argument("--port", default=8765, type=int, help="Port to bind WebSocket server.")
    interactive_parser.add_argument("--tts", default="piper", help="TTS provider (piper, edge, azure).")
    interactive_parser.add_argument("--voice", default="en_US-hfc_female-medium", help="TTS voice.")
    interactive_parser.add_argument("--wlk-url", default="ws://localhost:8000/asr", help="WhisperLiveKit server URL.")
    interactive_parser.add_argument("--llm", default="openai", help="LLM provider (openai, gemini, ollama).")
    interactive_parser.add_argument("--audio-device", default=None, help="Audio input device name (e.g. 'BlackHole 2ch'). Default: system default.")
    interactive_parser.add_argument("--monitor-device", default=None, help="Output device to forward captured audio for monitoring (e.g. 'MacBook Pro Speakers'). Enables hearing Zoom audio while capturing through BlackHole.")
    interactive_parser.add_argument("--no-browser", action="store_true", help="Do not open browser automatically.")
    interactive_parser.add_argument("--stt", default="auto", choices=["deepgram", "wlk", "auto"], help="STT backend: deepgram (cloud, fast), wlk (local whisper), auto (deepgram if key exists).")

    return parser


async def cmd_start(args: argparse.Namespace):
    """Handle start command."""
    logger.info("Starting Zoom AI Bot...")

    instances = args.instances or 1

    if instances > 1:
        # Multi-instance mode
        manager = MultiInstanceBotManager(num_instances=instances)
        await manager.run_forever()
    else:
        # Single instance mode
        bot = ZoomBot(
            meeting_id=args.meeting_id,
            meeting_password=args.meeting_password,
            bot_name=args.bot_name,
            device_index=int(args.device.split("video")[-1]) if args.device else None,
        )
        await bot.run_forever()


async def cmd_test_camera(args: argparse.Namespace):
    """Handle test-camera command."""
    logger.info(f"Testing virtual camera: {args.device}")

    # Create test pattern
    import numpy as np

    camera = VirtualCamera(device=args.device)

    if not camera.open():
        logger.error("Failed to open virtual camera")
        return 1

    logger.info("Streaming test pattern for 10 seconds...")

    try:
        for i in range(10 * 30):  # 10 seconds @ 30fps
            # Create test pattern with frame counter
            frame = np.zeros((720, 1280, 3), dtype=np.uint8)

            # Color gradient
            for x in range(1280):
                frame[:, x] = [
                    int(255 * (i % 30) / 30),
                    int(255 * x / 1280),
                    255 - int(255 * x / 1280),
                ]

            # Add text
            import cv2
            cv2.putText(
                frame,
                f"Frame: {i} | Device: {args.device}",
                (50, 50),
                cv2.FONT_HERSHEY_SIMPLEX,
                1,
                (255, 255, 255),
                2,
            )

            camera.write(frame)
            await asyncio.sleep(1/30)

        logger.info("Test complete")
        return 0

    except Exception as e:
        logger.error(f"Test failed: {e}")
        return 1
    finally:
        camera.close()


async def cmd_test_tts(args: argparse.Namespace):
    """Handle test-tts command."""
    from zoom_ai.tts import TTSManager

    logger.info("Testing TTS...")
    logger.info(f"Text: {args.text}")

    tts = TTSManager()

    audio_path = await tts.speak(args.text)
    logger.info(f"Audio saved to: {audio_path}")

    # Play audio
    await tts.speak_and_play(args.text)

    return 0


async def cmd_test_captions(args: argparse.Namespace):
    """Handle test-captions command."""
    logger.info("Testing captions reader...")
    logger.info(f"Meeting ID: {args.meeting_id}")
    logger.info(f"Duration: {args.duration} seconds")
    logger.info(f"Headless mode: {args.headless}")
    logger.info(f"Debug mode: {args.debug}")

    reader = ZoomCaptionsReader(
        meeting_id=args.meeting_id,
        meeting_password=args.meeting_password,
        display_name="Caption Test Bot",
        headless=args.headless,
        debug=args.debug,
    )

    output_file = args.output or f"logs/captions_{args.meeting_id}.txt"

    captions_logger = CaptionsLogger(output_file=output_file)
    reader.on_caption(captions_logger.on_caption)

    try:
        await reader.start()
        logger.info(f"Capturing captions for {args.duration} seconds...")
        await asyncio.sleep(args.duration)

        captions = captions_logger.get_all_captions()
        logger.info(f"Captured {len(captions)} captions")
        logger.info(f"Captions saved to: {output_file}")

        return 0

    except KeyboardInterrupt:
        logger.info("Test interrupted by user")
        return 0
    except Exception as e:
        logger.error(f"Captions test failed: {e}")
        return 1
    finally:
        await reader.stop()


async def cmd_test_audio_captions(args: argparse.Namespace):
    """Handle test-audio-captions command."""
    from zoom_ai.audio_captions import AudioCaptionReader, AudioCaptionLogger

    logger.info("Testing audio caption reader (Whisper)...")
    logger.info(f"Model: {args.model}")
    logger.info(f"Duration: {args.duration} seconds")
    logger.info(f"Language: {args.language}")

    reader = AudioCaptionReader(
        model_size=args.model,
        language=args.language,
    )

    output_file = args.output or f"logs/audio_captions_{args.model}.txt"

    captions_logger = AudioCaptionLogger(output_file=output_file)
    reader.on_caption(captions_logger.on_caption)

    try:
        await reader.start()
        logger.info(f"Capturing audio captions for {args.duration} seconds...")
        logger.info("Speak into your microphone or play audio...")

        await asyncio.sleep(args.duration)

        captions = captions_logger.get_all_captions()
        logger.info(f"Captured {len(captions)} captions")
        logger.info(f"Captions saved to: {output_file}")

        return 0

    except KeyboardInterrupt:
        logger.info("Test interrupted by user")
        return 0
    except Exception as e:
        logger.error(f"Audio captions test failed: {e}")
        import traceback
        traceback.print_exc()
        return 1
    finally:
        await reader.stop()


async def cmd_test_wlk(args: argparse.Namespace):
    """Handle test-wlk command."""
    from zoom_ai.wlk_captions import (
        test_wlk_captions,
        test_wlk_with_server,
        WhisperLiveKitStreamer,
        WLKCaptionLogger,
    )

    logger.info("Testing WhisperLiveKit captions...")

    if args.auto_server:
        # Auto-start server
        logger.info(f"Auto-starting WLK server with model: {args.model}")
        logger.info(f"Duration: {args.duration} seconds")
        logger.info(f"Language: {args.language}")
        logger.info(f"Diarization: {args.diarization}")

        return await test_wlk_with_server(
            model_size=args.model,
            language=args.language,
            duration=args.duration,
            diarization=args.diarization,
        )
    else:
        # Connect to existing server
        logger.info(f"Connecting to WLK server: {args.server_url}")
        logger.info(f"Duration: {args.duration} seconds")
        logger.info(f"Language: {args.language}")
        logger.info(f"Diarization: {args.diarization}")

        output_file = args.output or "logs/wlk_captions.txt"

        streamer = WhisperLiveKitStreamer(
            server_url=args.server_url,
            language=args.language,
            diarization=args.diarization,
        )

        caption_logger = WLKCaptionLogger(output_file=output_file)
        streamer.on_caption(caption_logger.on_caption)

        try:
            await streamer.start()
            logger.info(f"Capturing for {args.duration} seconds...")

            await asyncio.sleep(args.duration)

            captions = caption_logger.get_all_captions()
            logger.info(f"Captured {len(captions)} captions")
            logger.info(f"Captions saved to: {output_file}")

            return 0

        except KeyboardInterrupt:
            logger.info("Test interrupted by user")
            return 0
        except Exception as e:
            logger.error(f"WLK test failed: {e}")
            import traceback
            traceback.print_exc()
            return 1
        finally:
            await streamer.stop()


async def cmd_test_wlk_camera(args: argparse.Namespace):
    """Handle test-wlk-camera command - WLK + Virtual Camera integration."""
    from zoom_ai.wlk_camera_overlay import test_wlk_camera_overlay

    logger.info("Testing WLK + Virtual Camera integration...")
    logger.info(f"Server: {args.server_url}")
    logger.info(f"Duration: {args.duration} seconds")
    logger.info(f"Language: {args.language}")
    logger.info(f"Diarization: {args.diarization}")

    exit_code = await test_wlk_camera_overlay(
        wlk_server_url=args.server_url,
        language=args.language,
        diarization=args.diarization,
        duration=args.duration,
    )
    return exit_code


async def cmd_test_wlk_enhanced(args: argparse.Namespace):
    """Handle test-wlk-enhanced command - Enhanced WLK + Virtual Camera with Chinese support."""
    from zoom_ai.wlk_enhanced_overlay import test_enhanced_wlk_camera, CaptionStyle

    logger.info("Testing Enhanced WLK + Virtual Camera...")
    logger.info(f"Server: {args.server_url}")
    logger.info(f"Duration: {args.duration} seconds")
    logger.info(f"Language: {args.language}")
    logger.info(f"Style: {args.style}")
    logger.info(f"Diarization: {not args.no_diarization}")

    exit_code = await test_enhanced_wlk_camera(
        wlk_server_url=args.server_url,
        language=args.language,
        diarization=not args.no_diarization,
        duration=args.duration,
        style=args.style,
    )
    return exit_code


async def cmd_start_avatar_server(args: argparse.Namespace):
    """Handle start-avatar-server command - Start TalkingHead WebSocket server."""
    from zoom_ai.talking_head.ws_server import run_server

    logger.info("Starting TalkingHead 3D Avatar Server...")
    logger.info(f"Port: {args.port}")
    logger.info(f"TTS Voice: {args.voice}")
    logger.info(f"")
    logger.info(f"=== OBS Setup ===")
    logger.info(f"1. OBS → Sources → + → Browser Source")
    logger.info(f"2. URL: http://localhost:{args.port}")
    logger.info(f"3. Width: 1280, Height: 720")
    logger.info(f"4. Enable 'Start Virtual Camera' in OBS")
    logger.info(f"=================")

    await run_server(
        port=args.port,
        tts_voice=args.voice,
    )


async def cmd_test_talking_head(args: argparse.Namespace):
    """Handle test-talking-head command - Test TalkingHead with sample speech."""
    from zoom_ai.talking_head.ws_server import test_talking_head

    logger.info("Testing TalkingHead 3D Avatar...")
    logger.info(f"Port: {args.port}")
    logger.info(f"Text: {args.text}")
    logger.info(f"Voice: {args.voice}")

    exit_code = await test_talking_head(
        port=args.port,
        text=args.text,
        tts_voice=args.voice,
        open_browser=not args.no_browser,
    )
    return exit_code


async def cmd_test_avatar(args: argparse.Namespace):
    """Handle test-avatar command."""
    from zoom_ai.avatar import AvatarRendererFactory
    from zoom_ai.camera import VirtualCamera

    logger.info(f"Testing avatar for {args.duration} seconds...")

    camera = VirtualCamera()
    if not camera.open():
        logger.error("Failed to open virtual camera")
        return 1

    avatar = AvatarRendererFactory.create(
        renderer_type=settings.avatar_model,
        width=settings.output_width,
        height=settings.output_height,
        fps=settings.output_fps,
    )

    await avatar.start()

    try:
        # Stream for specified duration
        async for frame in avatar.stream():
            camera.write(frame)

        logger.info("Avatar test complete")
        return 0

    except Exception as e:
        logger.error(f"Avatar test failed: {e}")
        return 1
    finally:
        await avatar.stop()
        camera.close()


def main():
    """Main entry point."""
    parser = setup_parser()
    args = parser.parse_args()

    # Setup logging
    setup_logging()

    # Run command
    if args.command == "start":
        asyncio.run(cmd_start(args))
    elif args.command == "test-camera":
        exit_code = asyncio.run(cmd_test_camera(args))
        sys.exit(exit_code)
    elif args.command == "test-tts":
        exit_code = asyncio.run(cmd_test_tts(args))
        sys.exit(exit_code)
    elif args.command == "test-avatar":
        exit_code = asyncio.run(cmd_test_avatar(args))
        sys.exit(exit_code)
    elif args.command == "test-captions":
        exit_code = asyncio.run(cmd_test_captions(args))
        sys.exit(exit_code)
    elif args.command == "test-audio-captions":
        exit_code = asyncio.run(cmd_test_audio_captions(args))
        sys.exit(exit_code)
    elif args.command == "test-wlk":
        exit_code = asyncio.run(cmd_test_wlk(args))
        sys.exit(exit_code)
    elif args.command == "test-wlk-camera":
        exit_code = asyncio.run(cmd_test_wlk_camera(args))
        sys.exit(exit_code)
    elif args.command == "test-wlk-enhanced":
        exit_code = asyncio.run(cmd_test_wlk_enhanced(args))
        sys.exit(exit_code)
    elif args.command == "start-avatar-server":
        asyncio.run(cmd_start_avatar_server(args))
    elif args.command == "test-talking-head":
        exit_code = asyncio.run(cmd_test_talking_head(args))
        sys.exit(exit_code)
    elif args.command == "start-interactive":
        asyncio.run(cmd_start_interactive(args))
    else:
        parser.print_help()
        sys.exit(1)



async def cmd_start_interactive(args: argparse.Namespace):
    """
    Start the fully interactive AI assistant (Listening + Thinking + Avatar).
    """
    logger.info("Starting interactive Zoom AI Assistant...")
    
    # 1. Setup Brain
    from zoom_ai.brain.llm_client import create_llm_client
    from zoom_ai.brain.ai_brain import AIBrain
    
    try:
        if args.llm == "openai":
            key = settings.openai_api_key
        elif args.llm == "gemini":
            key = getattr(settings, "gemini_api_key", "")
        else:
            key = ""
            
        llm_client = create_llm_client(
            provider=args.llm, 
            api_key=key, 
            model=settings.openai_model if args.llm == "openai" else None,
            base_url=settings.openai_base_url if args.llm == "openai" else None
        )
        brain = AIBrain(llm_client=llm_client, bot_name=settings.bot_name)
    except Exception as e:
        logger.error(f"Failed to initialize AI Brain: {e}")
        return
        
    # 2. Setup STT Streamer (Deepgram or WLK)
    stt_backend = args.stt
    if stt_backend == "auto":
        stt_backend = "deepgram" if settings.deepgram_api_key else "wlk"
    
    if stt_backend == "deepgram":
        from zoom_ai.deepgram_stt import DeepgramStreamer
        if not settings.deepgram_api_key:
            logger.error("DEEPGRAM_API_KEY not set in .env!")
            return
        # Build keyword boost list from bot name + wake words.
        # The ":5" suffix tells Deepgram to weight this word 5x more than default,
        # reducing misreads like "Penny" → "Paddy" or "Penie".
        dg_keywords: list[str] = []
        if settings.bot_name:
            dg_keywords.append(f"{settings.bot_name}:5")
        for w in settings.wake_words.split(","):
            kw = w.strip()
            if kw and kw.lower() != settings.bot_name.lower():
                dg_keywords.append(f"{kw}:3")

        streamer = DeepgramStreamer(
            api_key=settings.deepgram_api_key,
            language="en",
            audio_device=args.audio_device,
            monitor_device=args.monitor_device,
            keywords=dg_keywords,
        )
        logger.info("[STT] Using Deepgram real-time streaming")

    else:
        from zoom_ai.wlk_captions import WhisperLiveKitStreamer
        streamer = WhisperLiveKitStreamer(
            server_url=args.wlk_url,
            audio_device=args.audio_device,
            monitor_device=args.monitor_device,
        )
        logger.info("[STT] Using WhisperLiveKit (local Whisper)")
    
    # 3. Setup TalkingHead
    from zoom_ai.talking_head.ws_server import TalkingHeadServer
    head = TalkingHeadServer(host=args.host, port=args.port, tts_provider=args.tts, tts_voice=args.voice)
    
    # 4. Setup Orchestrator
    from zoom_ai.orchestrator.wake_detector import WakeDetector
    from zoom_ai.orchestrator.conversation_orchestrator import ConversationOrchestrator
    
    wake_words = [w.strip() for w in settings.wake_words.split(",")]
    detector = WakeDetector(
        mode=settings.wake_mode,
        wake_words=wake_words,
        bot_name=settings.bot_name,
        fuzzy_threshold=settings.wake_fuzzy_threshold,
    )
    
    orchestrator = ConversationOrchestrator(
        wlk_streamer=streamer,
        brain=brain,
        talking_head=head,
        wake_detector=detector,
        silence_timeout=settings.silence_timeout,
        listening_timeout=settings.listening_timeout,
        echo_cooldown=settings.echo_cooldown
    )

    async def run_all():
        # Start individual components
        await head.start()
        await streamer.start()
        await orchestrator.start()
        
        if not args.no_browser:
            import webbrowser
            url = f"http://localhost:{args.port}"
            logger.info(f"Opening browser: {url}")
            webbrowser.open(url)
            
        logger.info("[Interactive] AI Assistant is running! Say the wake word to test.")
        
        try:
            # Run forever
            await asyncio.Event().wait()
        except (KeyboardInterrupt, asyncio.CancelledError):
            logger.info("Shutting down...")
        finally:
            await orchestrator.stop()
            await streamer.stop()
            await head.stop()

    await run_all()


if __name__ == "__main__":
    main()
