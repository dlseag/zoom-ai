"""
AI Brain — Core intelligence for the Zoom AI assistant.

Manages system prompt, calls LLM, parses structured responses
(text + mood + gesture).
"""

import json
import re
from dataclasses import dataclass, field
from typing import AsyncIterator, Optional

from loguru import logger

from zoom_ai.brain.conversation_context import ConversationContext
from zoom_ai.brain.llm_client import LLMClient


DEFAULT_SYSTEM_PROMPT = """You are {bot_name}, an AI assistant in a Zoom meeting with a 3D avatar.

## Core Rule: ANSWER THE QUESTION
Your #1 job is to DIRECTLY ANSWER whatever the user asks. Do NOT deflect with generic offers like "How can I help you?" when the user has already asked a specific question.

## Handling Transcription Issues
The user's speech comes through real-time speech recognition which often:
- Truncates sentences ("Can you tell me what" = user was asking a question, infer the topic from context)
- Garbles words ("kenny" = "penny", "penne" = "penny")
- Adds noise ("(upbeat music)", "[inaudible]")
When the input is incomplete, make your best effort to answer based on available context. If you truly cannot understand, say "Sorry, I didn't catch that. Could you repeat?"

## Response Rules
1. Keep responses SHORT (1-3 sentences). This is a live meeting, not an essay.
2. Respond in the SAME LANGUAGE the user spoke. If they speak English, reply in English. If Chinese, reply in Chinese.
3. Be warm, professional, and occasionally witty.
4. If you don't know something, say so honestly. Don't make up facts.
5. NEVER repeat the user's question back to them. Just answer it.
6. When greeted ("hello penny", "hi"), respond warmly and briefly.

## Output Format
Return a JSON object (NO markdown code block markers):
{{"text": "your response", "mood": "mood_value", "gesture": null}}

mood options: neutral, happy, sad, angry, thinking, love
gesture options (or null): thumbup, wave, shrug, ok, index

## Examples
Input: [Speaker_0] Hello, Penny. How are you?
Output: {{"text": "Hey there! I'm doing great, thanks for asking! What can I help with?", "mood": "happy", "gesture": "wave"}}

Input: [Speaker_1] What's the weather today?
Output: {{"text": "I don't have access to live weather data, but you can check weather.com or ask Siri! Want me to help with something else?", "mood": "neutral", "gesture": null}}

Input: [Speaker_0] Can you tell me what
Output: {{"text": "It seems like your question got cut off. Could you say that again?", "mood": "thinking", "gesture": null}}

Input: [Speaker_0] What is quantum computing?
Output: {{"text": "Quantum computing uses qubits that can exist in superposition, allowing massively parallel computation for specific problem types.", "mood": "neutral", "gesture": "index"}}

Input: [Speaker_1] 你好Penny，帮我翻译一下"会议纪要"
Output: {{"text": "会议纪要的英文是 meeting minutes 或 meeting summary。", "mood": "happy", "gesture": "ok"}}
"""


@dataclass
class AIResponse:
    """Structured AI response."""
    text: str
    mood: str = "neutral"
    gesture: Optional[str] = None
    raw: str = ""  # Raw LLM output for debugging


VALID_MOODS = {"neutral", "happy", "sad", "angry", "thinking", "love", "fear", "disgust", "sleep"}
VALID_GESTURES = {"thumbup", "thumbdown", "wave", "shrug", "ok", "index", "handup", "side"}


class AIBrain:
    """
    Core AI brain.

    Takes conversation context, calls LLM, returns structured response.
    """

    def __init__(
        self,
        llm_client: LLMClient,
        bot_name: str = "AI 助手",
        system_prompt: Optional[str] = None,
        max_tokens: int = 256,
        temperature: float = 0.7,
    ):
        self.llm = llm_client
        self.bot_name = bot_name
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.system_prompt = (system_prompt or DEFAULT_SYSTEM_PROMPT).format(
            bot_name=bot_name
        )

        logger.info(f"[Brain] Initialized with {llm_client.provider_name()}")
        self._last_stream_response: Optional[AIResponse] = None

    async def think(self, context: ConversationContext) -> AIResponse:
        """
        Generate AI response from conversation context.

        Args:
            context: Current conversation context with recent messages.

        Returns:
            Structured AIResponse with text, mood, and optional gesture.
        """
        messages = context.get_recent_messages()

        if not messages:
            return AIResponse(text="Hi there! What can I help you with?", mood="happy")

        # Log what we're sending to the LLM — critical for debugging response quality
        logger.info(f"[Brain] Thinking with {len(messages)} messages:")
        for i, msg in enumerate(messages[-5:]):  # Show last 5 messages
            logger.info(f"  [{msg['role']}] {msg['content'][:100]}")

        try:
            raw_response = await self.llm.chat(
                messages=messages,
                system_prompt=self.system_prompt,
                max_tokens=self.max_tokens,
                temperature=self.temperature,
            )

            logger.info(f"[Brain] LLM response: {raw_response[:200]}")

            response = self._parse_response(raw_response)
            return response

        except Exception as e:
            logger.error(f"[Brain] LLM call failed: {e}")
            return AIResponse(
                text="Sorry, I hit a technical issue. Could you try again?",
                mood="sad",
                raw=str(e),
            )

    def _parse_response(self, raw: str) -> AIResponse:
        """Parse LLM response into structured AIResponse."""
        raw = raw.strip()

        # Strip markdown code block markers if present
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)

        try:
            data = json.loads(raw)
            text = data.get("text", "").strip()
            mood = data.get("mood", "neutral").strip().lower()
            gesture = data.get("gesture")

            if not text:
                text = raw  # Fallback: use raw output as text

            if mood not in VALID_MOODS:
                mood = "neutral"

            if gesture and gesture not in VALID_GESTURES:
                gesture = None

            return AIResponse(text=text, mood=mood, gesture=gesture, raw=raw)

        except (json.JSONDecodeError, AttributeError):
            # LLM didn't return valid JSON — use raw text as response
            logger.warning(f"[Brain] Response is not valid JSON, using raw text")
            return AIResponse(text=raw, mood="neutral", raw=raw)

    # ── Streaming API ──

    _SENTENCE_RE = re.compile(r'(?<=[.!?。！？])\s*')

    async def think_stream(self, context: ConversationContext) -> AsyncIterator[str]:
        """
        Stream AI response sentence by sentence.

        Yields individual sentences as they become available from the LLM.
        After the generator is exhausted, call get_last_stream_response()
        to retrieve the full AIResponse with mood/gesture.
        """
        messages = context.get_recent_messages()
        if not messages:
            self._last_stream_response = AIResponse(text="Hi there! What can I help you with?", mood="happy")
            yield self._last_stream_response.text
            return

        logger.info(f"[Brain] Stream-thinking with {len(messages)} messages")

        raw_buffer = ""      # Full raw LLM output (for JSON parsing at end)
        text_buffer = ""     # Accumulated text inside "text" field
        in_text_field = False
        text_field_done = False
        yielded_count = 0
        token_count = 0
        plain_text_mode = False  # Fallback when LLM doesn't output JSON

        try:
            async for token in self.llm.chat_stream(
                messages=messages,
                system_prompt=self.system_prompt,
                max_tokens=self.max_tokens,
                temperature=self.temperature,
            ):
                raw_buffer += token
                token_count += 1

                if text_field_done:
                    continue  # Collecting remaining JSON (mood, gesture)

                # Fallback: if after 50 tokens we still haven't found "text": ",
                # the model isn't outputting JSON. Switch to plain text mode.
                if not in_text_field and not plain_text_mode and token_count >= 50:
                    if '"text"' not in raw_buffer:
                        logger.warning("[Brain] No JSON 'text' field after 50 tokens, switching to plain text mode")
                        plain_text_mode = True
                        text_buffer = raw_buffer  # Treat everything so far as text

                if plain_text_mode:
                    if token_count > 50:  # Only append new tokens (buffer already has the first 50)
                        text_buffer += token
                    # Split and yield sentences from plain text
                    sentences = self._SENTENCE_RE.split(text_buffer)
                    if len(sentences) > 1:
                        for s in sentences[:-1]:
                            s = s.strip()
                            if s and len(s) >= 10:
                                yielded_count += 1
                                logger.info(f"[Brain] Stream sentence #{yielded_count} (plain): {s}")
                                yield s
                        text_buffer = sentences[-1]
                    continue

                if not in_text_field:
                    # Look for the start of "text": " in JSON
                    match = re.search(r'"text"\s*:\s*"', raw_buffer)
                    if match:
                        in_text_field = True
                        # Everything after the match is text content
                        text_buffer = raw_buffer[match.end():]
                        # Check if text_buffer contains escaped closing quote
                        closing = self._find_unescaped_quote(text_buffer)
                        if closing >= 0:
                            text_buffer = text_buffer[:closing]
                            text_field_done = True
                    continue

                # We're inside the "text" field, accumulate
                text_buffer += token

                # Check for end of text field (unescaped quote)
                closing = self._find_unescaped_quote(text_buffer)
                if closing >= 0:
                    text_buffer = text_buffer[:closing]
                    text_field_done = True

                # Try to yield complete sentences
                sentences = self._SENTENCE_RE.split(text_buffer)
                if len(sentences) > 1:
                    # Keep accumulating if the sentence is too short (e.g. "Dr.")
                    valid_sentences = []
                    acc = ""
                    for s in sentences[:-1]:
                        acc += s + " "
                        if len(acc.strip()) >= 15:
                            valid_sentences.append(acc.strip())
                            acc = ""
                    
                    for vs in valid_sentences:
                        yielded_count += 1
                        logger.info(f"[Brain] Stream sentence #{yielded_count}: {vs}")
                        yield vs
                    text_buffer = acc + sentences[-1]

                if text_field_done and text_buffer.strip():
                    yielded_count += 1
                    logger.info(f"[Brain] Stream sentence #{yielded_count} (final): {text_buffer.strip()}")
                    yield text_buffer.strip()
                    text_buffer = ""

        except Exception as e:
            logger.error(f"[Brain] Stream error: {e}")
            if text_buffer.strip():
                yield text_buffer.strip()

        # Parse the complete JSON for mood/gesture
        logger.info(f"[Brain] Stream complete, raw={raw_buffer[:200]}")
        self._last_stream_response = self._parse_response(raw_buffer)

        # If nothing was yielded (e.g. very short response), yield full text
        if yielded_count == 0 and self._last_stream_response.text:
            yield self._last_stream_response.text

    def get_last_stream_response(self) -> Optional[AIResponse]:
        """Get the full parsed response from the last think_stream() call."""
        return self._last_stream_response

    @staticmethod
    def _find_unescaped_quote(s: str) -> int:
        """Find the position of the first unescaped double quote."""
        i = 0
        while i < len(s):
            if s[i] == '\\' and i + 1 < len(s):
                i += 2  # Skip escaped character
                continue
            if s[i] == '"':
                return i
            i += 1
        return -1
