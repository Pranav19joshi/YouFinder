import asyncio
import json

import numpy as np
import pytest

from finder.labels import label_items, read_labels, version
from finder.llm.base import LLMError
from finder.questions import load_questions
from finder.scoring import CATCH_ALL, box_tables
from finder.shortlist import Shortlist
from finder.store import Store
from finder.youtube import Video

BOOK = load_questions()


def make_video(video_id, title="", date="2020-01-01", length=60):
    return Video(video_id, title or video_id, "", "Channel", "UC1", length, date, "")


class FakeProvider:
    name, batch = "fake", 2

    def __init__(self, forget=False):
        self.texts, self.forget = [], forget

    async def run(self, prompt, text, schema):
        self.texts.append(text)
        numbers = [int(line.split()[1]) for line in text.splitlines() if line.startswith("Number ")]
        if self.forget:
            numbers = numbers[1:]
        items = [{"number": n, "labels": ["mood | Funny | high"]} for n in numbers]
        return schema.model_validate_json(json.dumps({"items": items}))


def test_reads_good_labels_and_skips_bad_ones():
    labels = read_labels([
        "place | Street | HIGH", "place | Nature | low", "mood | Hilarious | high",
        "nothing | Street | high", "mood | Funny | unknown", "rubbish",
        "looks | Glasses | high", "looks | Long hair | low",
    ], BOOK.questions)
    assert labels == {
        "place": [("Street", "high")],
        "looks": [("Glasses", "high"), ("Long hair", "low")],
    }


def test_catch_all_labels_are_weak():
    question = BOOK.questions["p_makes"]
    labels = {"a": {"p_makes": [("A mix", "high")]}, "b": {"p_makes": [("Gaming", "high")]}}
    assert box_tables(question, labels)[0][0] == {"a": ("A mix", "low"), "b": ("Gaming", "high")}
    options = {option for q in BOOK.questions.values() for option in q.options}
    assert CATCH_ALL <= options  # no spelling mistakes


def test_batches_keep_their_order():
    provider = FakeProvider()
    labels = asyncio.run(label_items(provider, "label_videos", [BOOK.questions["mood"]], ["a", "b", "c"]))
    assert labels == [{"mood": [("Funny", "high")]}] * 3
    assert len(provider.texts) == 2


def test_a_forgotten_video_is_an_error():
    with pytest.raises(LLMError, match="missing"):
        asyncio.run(label_items(FakeProvider(forget=True), "label_videos", [], ["a", "b"]))


def test_labels_are_saved_until_the_questions_change():
    store = Store(":memory:")
    store.save_videos([make_video("a"), make_video("b")])
    now = version("label_videos", [BOOK.questions["mood"]])
    assert store.labels("a", now) is None
    store.save_labels("a", {"looks": [("Glasses", "high"), ("Long hair", "low")]}, now)
    store.save_labels("b", {}, now)
    assert store.labels("a", now) == {"looks": [("Glasses", "high"), ("Long hair", "low")]}
    assert store.labels("b", now) == {}
    assert store.labels("a", version("label_videos", [BOOK.questions["place"]])) is None


def test_shortlist_uses_every_query_and_the_search_place():
    words = ["boat", "cat", "news"]

    def embed(texts):
        return [np.array([float(word in text) for word in words]) for text in texts]

    videos = [make_video("1", "boat"), make_video("2", "cat"), make_video("3", "news"), make_video("4", "x")]
    shortlist = Shortlist(embed)
    assert set(shortlist.best(["boat", "cat"], videos, 2)) == {"1", "2"}
    assert list(shortlist.best(["boat", "cat"], videos, 2, {"2": 0, "1": 40})) == ["2", "1"]
