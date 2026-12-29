"""Uses a fake AI, so running the tests costs nothing."""

import asyncio
import json
import subprocess

import pytest

from finder.llm import claude
from finder.llm.base import LLMError
from finder.llm.providers import make_provider
from finder.queries import Phrases, make_phrases

GOOD = ["man falls off boat", "boat fail compilation", "waving on a boat gone wrong", "funny lake accident"]


class FakeProvider:
    name = "fake"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    async def run(self, prompt, text, schema):
        self.calls.append((prompt, text))
        return schema.model_validate_json(self.replies.pop(0))


def reply(phrases):
    return json.dumps({"phrases": phrases})


def run(provider, *args, **kwargs):
    return asyncio.run(make_phrases(provider, *args, **kwargs))


def test_good_answer_and_what_the_ai_is_told():
    provider = FakeProvider(reply(GOOD))
    assert run(provider, "man falls off a boat", {"Where was it?": "Nature"}) == GOOD
    prompt, text = provider.calls[0]
    assert "Never present a guess as fact" in prompt
    assert "man falls off a boat" in text and "Where was it? Nature" in text


@pytest.mark.parametrize("bad", [
    "not json",
    reply(GOOD[:3]),
    reply([*GOOD[:3], " "]),
    reply([*GOOD[:3], "Boat off falls MAN"]),
    reply([*GOOD[:3], "x" * 101]),
])
def test_bad_answer_gets_one_retry(bad):
    provider = FakeProvider(bad, reply(GOOD))
    assert run(provider, "clue") == GOOD
    assert "Your last answer was invalid" in provider.calls[1][0]


def test_two_bad_answers_give_a_clear_error():
    provider = FakeProvider("not json", reply(GOOD[:2]))
    with pytest.raises(LLMError, match="invalid answer twice"):
        run(provider, "clue")
    assert len(provider.calls) == 2


def test_later_searches_can_ask_for_fewer():
    assert run(FakeProvider(reply(GOOD[:2])), "clue", count=2) == GOOD[:2]


def test_unknown_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "nope")
    with pytest.raises(LLMError, match="claude, gemini, groq"):
        make_provider()


def test_claude_gets_no_tools_and_no_api_key(monkeypatch):
    seen = {}

    def fake_run(command, **kwargs):
        seen.update(kwargs, command=command)
        out = json.dumps({"structured_output": {"phrases": GOOD}, "usage": {"input_tokens": 5}})
        return subprocess.CompletedProcess(command, 0, out, "")

    monkeypatch.setattr(claude, "find_claude", lambda: "claude")
    monkeypatch.setattr(claude.subprocess, "run", fake_run)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-value")
    provider = claude.ClaudeProvider()

    assert asyncio.run(provider.run("prompt", "text", Phrases)).phrases == GOOD
    assert seen["command"][seen["command"].index("--tools") + 1] == ""
    assert "ANTHROPIC_API_KEY" not in seen["env"]
    assert provider.tokens == 5
