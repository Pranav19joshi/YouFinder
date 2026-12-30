"""Picks the AI. LLM_PROVIDER in .env does the searching and labelling; typed answers can use another."""

import os

from finder.llm.base import LLMError, LLMProvider

NAMES = ("claude", "gemini", "groq")


def main_name() -> str:
    return os.environ.get("LLM_PROVIDER", "").strip().lower() or "claude"


def reader_names() -> list[str]:
    """Who can read typed answers, best first. ANSWER_PROVIDER moves one to the front.

    Groq comes first because it's the quickest. The public version never offers Claude.
    """
    names = [n for n in ("groq", "gemini") if os.environ.get(f"{n.upper()}_API_KEY", "").strip()]
    if not os.environ.get("FINDER_PUBLIC"):
        names.append("claude")
    first = os.environ.get("ANSWER_PROVIDER", "").strip().lower()
    return sorted(names, key=lambda name: name != first)


def make_provider(name: str | None = None) -> LLMProvider:
    """Imports only the provider in use, because Gemini's package is slow to load."""
    name = name or main_name()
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
