"""
LLM client abstraction layer.

Supports multiple LLM backends:
- Google Gemini (recommended default — free tier generous)
- OpenAI / GPT-compatible APIs
- Local Ollama
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import AsyncIterator, Optional

from loguru import logger


class LLMClient(ABC):
    """Abstract LLM client interface."""

    @abstractmethod
    async def chat(
        self,
        messages: list[dict],
        system_prompt: str,
        max_tokens: int = 256,
        temperature: float = 0.7,
    ) -> str:
        """Send chat completion request, return response text."""
        ...

    async def chat_stream(
        self,
        messages: list[dict],
        system_prompt: str,
        max_tokens: int = 256,
        temperature: float = 0.7,
    ) -> AsyncIterator[str]:
        """Stream chat completion tokens. Default: fallback to non-stream."""
        result = await self.chat(messages, system_prompt, max_tokens, temperature)
        yield result

    @abstractmethod
    def provider_name(self) -> str: ...


class GeminiClient(LLMClient):
    """Google Gemini API client."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-2.5-flash",
    ):
        self.api_key = api_key
        self.model = model

    def provider_name(self) -> str:
        return f"Gemini ({self.model})"

    async def chat(
        self,
        messages: list[dict],
        system_prompt: str,
        max_tokens: int = 256,
        temperature: float = 0.7,
    ) -> str:
        try:
            import google.generativeai as genai
        except ImportError:
            raise ImportError(
                "google-generativeai is required: uv pip install google-generativeai"
            )

        genai.configure(api_key=self.api_key)
        model = genai.GenerativeModel(
            model_name=self.model,
            system_instruction=system_prompt,
            generation_config=genai.GenerationConfig(
                max_output_tokens=max_tokens,
                temperature=temperature,
            ),
        )

        # Convert messages to Gemini format
        history = []
        for msg in messages[:-1]:
            role = "model" if msg["role"] == "assistant" else "user"
            history.append({"role": role, "parts": [msg["content"]]})

        chat = model.start_chat(history=history)
        last_msg = messages[-1]["content"] if messages else ""

        response = await chat.send_message_async(last_msg)
        return response.text


class OpenAIClient(LLMClient):
    """OpenAI / GPT-compatible API client."""

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4o-mini",
        base_url: Optional[str] = None,
    ):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url

    def provider_name(self) -> str:
        return f"OpenAI ({self.model})"

    async def chat(
        self,
        messages: list[dict],
        system_prompt: str,
        max_tokens: int = 256,
        temperature: float = 0.7,
    ) -> str:
        try:
            from openai import AsyncOpenAI
        except ImportError:
            raise ImportError("openai is required: uv pip install openai")

        client = AsyncOpenAI(api_key=self.api_key, base_url=self.base_url)

        full_messages = [{"role": "system", "content": system_prompt}] + messages

        response = await client.chat.completions.create(
            model=self.model,
            messages=full_messages,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        content = response.choices[0].message.content
        if content is None:
            logger.warning("[LLM] API returned null content, falling back")
            return '{"text": "Sorry, I didn\'t catch that. Could you say it again?", "mood": "thinking"}'
        return content

    async def chat_stream(
        self,
        messages: list[dict],
        system_prompt: str,
        max_tokens: int = 256,
        temperature: float = 0.7,
    ) -> AsyncIterator[str]:
        """Stream chat completion tokens via OpenAI-compatible API."""
        try:
            from openai import AsyncOpenAI
        except ImportError:
            raise ImportError("openai is required: uv pip install openai")

        client = AsyncOpenAI(api_key=self.api_key, base_url=self.base_url)
        full_messages = [{"role": "system", "content": system_prompt}] + messages

        response = await client.chat.completions.create(
            model=self.model,
            messages=full_messages,
            max_tokens=max_tokens,
            temperature=temperature,
            stream=True,
        )

        async for chunk in response:
            delta = chunk.choices[0].delta.content if chunk.choices[0].delta else None
            if delta:
                yield delta


class OllamaClient(LLMClient):
    """Local Ollama client."""

    def __init__(
        self,
        model: str = "qwen2.5:7b",
        base_url: str = "http://localhost:11434",
    ):
        self.model = model
        self.base_url = base_url

    def provider_name(self) -> str:
        return f"Ollama ({self.model})"

    async def chat(
        self,
        messages: list[dict],
        system_prompt: str,
        max_tokens: int = 256,
        temperature: float = 0.7,
    ) -> str:
        try:
            import httpx
        except ImportError:
            raise ImportError("httpx is required: uv pip install httpx")

        full_messages = [{"role": "system", "content": system_prompt}] + messages

        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": self.model,
                    "messages": full_messages,
                    "stream": False,
                    "options": {
                        "num_predict": max_tokens,
                        "temperature": temperature,
                    },
                },
            )
            response.raise_for_status()
            data = response.json()
            return data["message"]["content"]


def create_llm_client(
    provider: str,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
) -> LLMClient:
    """Factory function to create an LLM client from config."""
    provider = provider.lower()

    if provider == "gemini":
        if not api_key:
            raise ValueError("GEMINI_API_KEY is required for Gemini provider")
        return GeminiClient(
            api_key=api_key,
            model=model or "gemini-2.5-flash",
        )
    elif provider == "openai":
        if not api_key:
            raise ValueError("OPENAI_API_KEY is required for OpenAI provider")
        return OpenAIClient(
            api_key=api_key,
            model=model or "gpt-4o-mini",
            base_url=base_url,
        )
    elif provider == "ollama":
        return OllamaClient(
            model=model or "qwen2.5:7b",
            base_url=base_url or "http://localhost:11434",
        )
    else:
        raise ValueError(f"Unknown LLM provider: {provider}")
