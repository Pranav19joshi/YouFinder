"""Picks the provider named by LLM_PROVIDER in .env."""

import os

from finder.llm.base import LLMError, LLMProvider

NAMES = ("claude", "gemini", "groq")


def make_provider() -> LLMProvider:
    """Imports only the provider in use, because Gemini's package is slow to load."""
    name = os.environ.get("LLM_PROVIDER", "").strip().lower() or "claude"
    if name == "claude":
        from finder.llm.claude import ClaudeProvider

        return ClaudeProvider()
    if name == "gemini":
        from finder.llm.gemini import GeminiProvider

        return GeminiProvider()
    if name == "groq":
        from finder.llm.groq import GroqProvider

        return GroqProvider()
    raise LLMError(f"LLM_PROVIDER is '{name}'. Use one of: {', '.join(NAMES)}.")
