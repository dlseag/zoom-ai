"""
Main Conversation Orchestrator.

Ties together WLK transcription, AIBrain, and TalkingHead frontend.
Manages the loop of listening, waking, thinking, and speaking.
"""

import asyncio
import time
from typing import Optional

from loguru import logger

from zoom_ai.wlk_captions import WLKCaptionEvent
from zoom_ai.talking_head.ws_server import TalkingHeadServer
from zoom_ai.brain.ai_brain import AIBrain, AIResponse
from zoom_ai.brain.conversation_context import ConversationContext
from zoom_ai.orchestrator.echo_filter import EchoFilter
from zoom_ai.orchestrator.state_machine import StateMachine, BotState
from zoom_ai.orchestrator.wake_detector import WakeDetector, WakeResult


class ConversationOrchestrator:
    """
    Main controller for interactive virtual assistant.
    """

    def __init__(
        self,
        wlk_streamer,  # Any STT streamer with on_caption/mute/unmute
        brain: AIBrain,
        talking_head: TalkingHeadServer,
        wake_detector: WakeDetector,
        silence_timeout: float = 2.0,
        listening_timeout: float = 30.0,
        echo_cooldown: float = 1.5,
    ):
        self.wlk = wlk_streamer
        self.brain = brain
        self.head = talking_head
        
        self.silence_timeout = silence_timeout
        self.listening_timeout = listening_timeout
        
        self.state_machine = StateMachine()
        self.wake_detector = wake_detector
        self.echo_filter = EchoFilter(cooldown_seconds=echo_cooldown)
        self.context = ConversationContext()
        
        # Tasks & timers
        self._is_running = False
        self._silence_timer: Optional[asyncio.Task] = None
        self._listening_timer: Optional[asyncio.Task] = None
        self._last_speech_time: float = 0

        # Queued wake: if someone says the wake word while bot is
        # SPEAKING/THINKING, we buffer it and re-trigger on return to IDLE
        self._queued_wake: Optional[str] = None

        # Register callbacks
        self.wlk.on_caption(self._on_caption)
        self.state_machine.on_transition(self._on_state_change)

    async def start(self):
        """Start the orchestrator."""
        self._is_running = True
        logger.info("[Orchestrator] Started in IDLE state")

    async def stop(self):
        """Stop the orchestrator."""
        self._is_running = False
        self._cancel_timers()
        logger.info("[Orchestrator] Stopped")

    def _cancel_timers(self):
        if self._silence_timer:
            self._silence_timer.cancel()
            self._silence_timer = None
        if self._listening_timer:
            self._listening_timer.cancel()
            self._listening_timer = None

    def _on_state_change(self, old_state: BotState, new_state: BotState):
        """Handle state transitions."""
        if new_state == BotState.IDLE:
            self._cancel_timers()
            # DON'T clear context — keep conversation history for multi-turn.
            # Context self-trims by age (max_age_seconds) and count (max_messages).
            asyncio.create_task(self.head.set_mood("neutral"))
            
            # Resume audio streaming to WLK
            self.wlk.unmute()
            
            # If a wake word was queued during SPEAKING/THINKING, trigger it now
            if self._queued_wake:
                queued = self._queued_wake
                self._queued_wake = None
                logger.info(f"[Orchestrator] 🔄 Processing queued wake: '{queued}'")
                self.state_machine.transition_to(BotState.LISTENING)
            
        elif new_state == BotState.LISTENING:
            asyncio.create_task(self.head.set_mood("happy"))
            self._last_speech_time = time.time()
            self._is_first_silence = True  # First timeout after wake gets extra grace
            self._start_listening_timer()
            self._start_silence_timer()
            
        elif new_state == BotState.THINKING:
            self._cancel_timers()
            asyncio.create_task(self.head.set_mood("thinking"))
            # Mute audio to WLK: from now until IDLE, we don't want
            # bot's own TTS output polluting the Whisper context
            self.wlk.mute()
            
        elif new_state == BotState.SPEAKING:
            pass

    def _on_caption(self, event: WLKCaptionEvent):
        """Handle incoming transcriptions from WLK."""
        if not self._is_running:
            return

        logger.debug(f"[Orchestrator] Caption: final={event.is_final}, text='{event.text}'")

        # 1. Echo Filtering
        if self.echo_filter.should_filter(event.text):
            logger.debug(f"[Orchestrator] Echo filtered: '{event.text}'")
            return

        # Update last speech time if we're listening
        if self.state_machine.is_listening():
            self._last_speech_time = time.time()
            logger.info(f"[Orchestrator] LISTENING got: '{event.text}'")

            # Fast-path: FINAL transcript means Deepgram's endpointing confirmed
            # the utterance is complete. Skip silence timeout entirely → save ~1.5s.
            if event.is_final and event.text.strip():
                self._cancel_timers()
                logger.info("[Orchestrator] ⚡ FINAL transcript → THINKING immediately")
                self.context.add_user_message(event.speaker, event.text, is_final=True)
                self.state_machine.transition_to(BotState.THINKING)
                asyncio.create_task(self._process_query())
                return

            # Interim: keep resetting the silence timer as a fallback
            self._start_silence_timer()

        self.context.add_user_message(event.speaker, event.text, event.is_final)

        # 2. Wake Detection
        current = self.state_machine.current_state
        
        if current == BotState.IDLE:
            # Normal wake detection
            wake_result = self.wake_detector.detect(event.text)
            if wake_result != WakeResult.NONE:
                logger.info(f"[Orchestrator] 🎯 Wake triggered! type={wake_result.value}, text='{event.text}'")
                self.state_machine.transition_to(BotState.LISTENING)

        elif current in (BotState.SPEAKING, BotState.THINKING):
            # Buffer wake word for later — don't discard it
            wake_result = self.wake_detector.detect(event.text)
            if wake_result != WakeResult.NONE:
                self._queued_wake = event.text
                logger.info(f"[Orchestrator] 📥 Wake queued (bot busy): '{event.text}'")

    def _start_silence_timer(self):
        """Start or reset the silence timer during LISTENING."""
        if self._silence_timer:
            self._silence_timer.cancel()
            
        async def _wait_for_silence():
            # First silence after wake detection gets extra patience.
            # User typically pauses ~2s between "Hello Penny" and their question.
            if getattr(self, '_is_first_silence', False):
                timeout = self.silence_timeout + 1.5
                self._is_first_silence = False
                logger.debug(f"[Orchestrator] Post-wake grace: silence timeout = {timeout:.1f}s")
            else:
                timeout = self.silence_timeout

            await asyncio.sleep(timeout)
            if not self.state_machine.is_listening():
                return
                
            # Check if the last word looks truncated (1-2 chars = likely incomplete)
            last_text = self.context.get_last_user_text() or ""
            pending = self.context.get_pending_text()
            check_text = pending or last_text
            
            if check_text:
                last_word = check_text.strip().split()[-1] if check_text.strip() else ""
                if len(last_word) <= 2 and last_word.isalpha():
                    logger.info(
                        f"[Orchestrator] Last word '{last_word}' looks truncated, "
                        f"extending silence timeout by 2s"
                    )
                    await asyncio.sleep(2.0)
                    if not self.state_machine.is_listening():
                        return
            
            logger.info("[Orchestrator] Silence timeout reached, transitioning to THINKING")

            # Commit any pending partial transcript. Deepgram's FINAL often
            # arrives AFTER the silence timeout, so the user's question is
            # stuck in _pending_partial and invisible to the LLM.
            pending = self.context.get_pending_text()
            if pending:
                speaker = getattr(self.context, '_pending_speaker', None) or 'Unknown'
                logger.info(f"[Orchestrator] Committing pending partial: '{pending[:60]}'")
                self.context.add_user_message(speaker, pending, is_final=True)

            self.state_machine.transition_to(BotState.THINKING)
            asyncio.create_task(self._process_query())

        self._silence_timer = asyncio.create_task(_wait_for_silence())

    def _start_listening_timer(self):
        """Start the max listening duration timer."""
        if self._listening_timer:
            self._listening_timer.cancel()
            
        async def _max_listen():
            await asyncio.sleep(self.listening_timeout)
            if self.state_machine.is_listening():
                logger.warning("[Orchestrator] Max listening duration reached, returning to IDLE")
                self.state_machine.reset()

        self._listening_timer = asyncio.create_task(_max_listen())

    async def _process_query(self):
        """Process the collected context and generate response (streaming)."""
        try:
            t0 = time.time()
            segment_count = 0
            total_chars = 0
            t_first_sentence = None
            full_text_parts = []
            tts_tasks = []
            previous_sentence = None

            # Clear the event BEFORE any TTS task is created, so even if the
            # browser finishes playback before we reach the wait(), the signal
            # is captured correctly.
            self.head.speak_finished_event.clear()

            async for sentence in self.brain.think_stream(self.context):
                if segment_count == 0:
                    t_first_sentence = time.time()
                    if not self.state_machine.transition_to(BotState.SPEAKING):
                        return
                    self.echo_filter.start_speaking("")

                if previous_sentence is not None:
                    tts_tasks.append(asyncio.create_task(self.head.speak_segment(
                        previous_sentence,
                        segment_index=segment_count - 1,
                        is_last=False,
                        mood="neutral"
                    )))

                previous_sentence = sentence
                segment_count += 1
                total_chars += len(sentence)
                full_text_parts.append(sentence)
                self.echo_filter.append_spoken_text(sentence)

            if previous_sentence is not None:
                tts_tasks.append(asyncio.create_task(self.head.speak_segment(
                    previous_sentence,
                    segment_index=segment_count - 1,
                    is_last=True,
                    mood="neutral"
                )))

            if tts_tasks:
                await asyncio.gather(*tts_tasks)

            t_stream_done = time.time()

            # Get the full parsed response (mood, gesture)
            response = self.brain.get_last_stream_response()
            if response:
                self.context.add_assistant_message(response.text)

                # Send final mood/gesture now that we know them
                if response.mood and response.mood != "neutral":
                    await self.head.set_mood(response.mood)
                if response.gesture:
                    await self.head.play_gesture(response.gesture)
            else:
                self.context.add_assistant_message(" ".join(full_text_parts))

            # Mark the last segment
            if segment_count > 0:
                await self.head.broadcast({
                    "type": "speak_audio_segment_meta",
                    "data": {"totalSegments": segment_count}
                })

            full_text = " ".join(full_text_parts)
            logger.info(f"[Orchestrator] Speaking (stream): {full_text[:80]}...")
            
            logger.info(
                f"[Orchestrator] ⏱️ Stream Timing: "
                f"first_sentence={t_first_sentence - t0 if t_first_sentence else 0:.1f}s, "
                f"all_segments_generated={t_stream_done - t0:.1f}s, "
                f"segments={segment_count}, chars={total_chars}"
            )

            # Wait for precise event from frontend instead of brittle sleep
            if segment_count == 0:
                logger.info("[Orchestrator] No segments sent, skipping speak_finished wait")
            else:
                try:
                    fallback_timeout = max(5.0, (total_chars * 0.1) + 5.0)
                    await asyncio.wait_for(self.head.speak_finished_event.wait(), timeout=fallback_timeout)
                    logger.info(f"[Orchestrator] Precisely caught speak_finished via WebSocket!")
                except asyncio.TimeoutError:
                    logger.warning(f"[Orchestrator] Timeout waiting for WS speak_finished, returning to IDLE anyway")

        except Exception as e:
            logger.error(f"[Orchestrator] Error processing query: {e}")
            import traceback
            traceback.print_exc()

            # Fallback to serial mode
            try:
                response = await self.brain.think(self.context)
                self.context.add_assistant_message(response.text)
                if self.state_machine.transition_to(BotState.SPEAKING):
                    self.echo_filter.start_speaking(response.text)
                    logger.info(f"[Orchestrator] Speaking (fallback): {response.text}")
                    await self.head.speak(response.text, mood=response.mood)
                    await asyncio.sleep(max(1.5, len(response.text) / 15.0))
            except Exception as e2:
                logger.error(f"[Orchestrator] Fallback also failed: {e2}")

        finally:
            self.echo_filter.stop_speaking()
            self.state_machine.reset()
