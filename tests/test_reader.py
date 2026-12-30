import asyncio
import json

import pytest

from finder.llm.base import LLMError
from finder.llm.providers import reader_names
from finder.questions import load_questions
from finder.reader import Reader, read_answer

BOOK = load_questions()


class FakeReader:
    name = "fake"

    def __init__(self, *answers):
        self.answers, self.texts, self.prompts = list(answers), [], []

    async def run(self, prompt, text, schema):
        self.prompts.append(prompt)
        self.texts.append(text)
        matches = [{"option": o, "percent": p} for o, p in self.answers.pop(0)]
        return schema.model_validate_json(json.dumps({"matches": matches}))


def read(provider, qid="place", typed="by a lake"):
    return asyncio.run(read_answer(provider, "a clue", BOOK.questions[qid], typed))


def test_gives_chances():
    provider = FakeReader([("Nature", 70), ("Street", 20), ("In a vehicle", 0)])
    assert read(provider) == {"Nature": 0.7, "Street": 0.2}
    assert "by a lake" in provider.texts[0] and "Something else" not in provider.texts[0]


def test_only_pick_one_is_limited_to_100():
    assert read(FakeReader([("Nature", 90), ("Street", 90)])) == {"Nature": 0.5, "Street": 0.5}
    both = {"Glasses": 0.9, "Long hair": 0.9}
    assert read(FakeReader([("Glasses", 90), ("Long hair", 90)]), "looks") == both


def test_a_made_up_option_is_sent_back_once():
    provider = FakeReader([("Lake", 90)], [("Nature", 90)])
    assert read(provider) == {"Nature": 0.9}
    assert "'Lake' isn't one of the options" in provider.prompts[1]
    with pytest.raises(LLMError):
        read(FakeReader([("Lake", 90)], [("Lake", 90)]))


def test_who_can_read_answers(monkeypatch):
    for name in ("GEMINI_API_KEY", "GROQ_API_KEY", "ANSWER_PROVIDER", "FINDER_PUBLIC"):
        monkeypatch.setenv(name, "")
    assert reader_names() == ["claude"]
    monkeypatch.setenv("GROQ_API_KEY", "test")
    assert reader_names() == ["groq", "claude"]
    monkeypatch.setenv("ANSWER_PROVIDER", "claude")
    assert reader_names() == ["claude", "groq"]
    monkeypatch.setenv("FINDER_PUBLIC", "1")
    assert reader_names() == ["groq"]


class Broken:
    name = "groq"

    async def run(self, prompt, text, schema):
        raise LLMError("Groq error: 429")


def test_moves_to_the_backup_and_stays_there():
    working = FakeReader([("Nature", 90)], [("Street", 90)])
    made = []

    def make(name):
        made.append(name)
        return Broken() if name == "groq" else working

    reader = Reader(["groq", "claude"], make)
    assert reader.read("", BOOK.questions["place"], "a lake") == {"Nature": 0.9} and reader.name == "claude"
    reader.read("", BOOK.questions["place"], "a road")
    assert made == ["groq", "claude", "claude"]
    reader.use("groq")
    reader.use("nobody")
    assert reader.name == "groq"


def test_says_why_when_nobody_can_read_it():
    with pytest.raises(LLMError, match="429"):
        Reader(["groq"], lambda name: Broken()).read("", BOOK.questions["place"], "a lake")
