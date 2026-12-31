"""Plays through the web server with fake sources."""

import time

import pytest

import app
from finder import setup
from finder.llm.base import LLMError
from finder.reader import Reader
from tests.test_game import BOOK, FakeSources, make_people


@pytest.fixture
def sources(monkeypatch):
    sources = FakeSources()
    sources.reader = Reader(["groq", "claude"], None)
    monkeypatch.setattr(setup, "load", lambda shortlist: (sources, BOOK))
    monkeypatch.setattr(app, "shortlist", lambda: None)
    monkeypatch.setenv("FINDER_PUBLIC", "")
    app.games.clear()
    return sources


class Page:
    def __init__(self, knows=False, reader="groq"):
        self.web = app.server.test_client()
        sent = {"clue": "a man falls off a boat", "knows": knows, "reader": reader}
        self.now = self.web.post("/api/games", json=sent).json
        self.wait()

    def wait(self):
        for _ in range(500):
            self.now = self.web.get(f"/api/games/{self.now['id']}").json
            if not self.now["busy"]:
                return self
            time.sleep(0.01)
        raise AssertionError("still busy")

    def send(self, action, **more):
        reply = self.web.post(
            f"/api/games/{self.now['id']}", json={"turn": self.now["turn"], "action": action, **more}
        )
        assert reply.status_code == 200
        return self.wait()

    def skip_all(self):
        while self.now["step"] == "question":
            self.send("answer", picks=["Not sure"])
        return self


def test_whole_game(sources):
    page = Page()
    assert page.now["question"]["text"] == "What was going on?"
    page.skip_all()
    assert page.now["step"] == "videos" and len(page.now["shown"]) == 5
    page.send("none")
    assert page.now["question"]["id"] == "exact_words"
    page.skip_all()
    video = page.now["shown"][0]
    page.send("accept", value=video["id"])
    assert page.now["step"] == "over" and page.now["found"]["title"] == video["title"]


def test_typed_answer_and_skipping_to_the_videos(sources):
    sources.reading = {"Prank": 0.8}
    page = Page().send("answer", picks=[], typed="he got tricked")
    assert "Prank (80%)" in page.now["notes"][0]
    assert page.now["known"] == ["he got tricked"]
    assert page.now["can_show"] and 0 < page.now["progress"] < 1
    page.send("show")
    assert page.now["step"] == "videos" and len(page.now["shown"]) == 5 and page.now["asked"] == 1
    page.send("none")
    assert page.now["question"]["id"] == "exact_words" and not page.now["can_show"]  # it has to search first


def test_second_click_is_ignored(sources):
    page = Page()
    click = {"turn": page.now["turn"], "action": "answer", "picks": ["Prank"]}
    page.web.post(f"/api/games/{page.now['id']}", json=click)
    page.wait()
    page.web.post(f"/api/games/{page.now['id']}", json=click)
    assert page.wait().now["asked"] == 1


@pytest.mark.parametrize("sent", [
    {"action": "answer", "picks": ["Lake"]}, {"action": "answer", "picks": []}, {"action": "none"},
    {"action": "answer", "picks": [], "typed": "x" * 201}, {"action": "accept", "value": "nope"}, {},
])
def test_wrong_requests_change_nothing(sources, sent):
    page = Page()
    reply = page.web.post(f"/api/games/{page.now['id']}", json={"turn": 0, **sent})
    assert reply.status_code == 400
    assert page.wait().now["asked"] == 0 and page.now["step"] == "question"


def test_error_is_plain_and_can_be_retried(sources):
    def broken(*args):
        raise LLMError("Claude's plan limit is used up for now.")

    working, sources.search = sources.search, broken
    page = Page()
    assert page.now["step"] == "retry" and page.now["problem"] == "Claude's plan limit is used up for now."
    sources.search = working
    page.send("retry")
    assert page.now["step"] == "question" and not page.now["problem"]


def test_setup_problem_is_shown(sources, monkeypatch):
    def broken(shortlist):
        raise LLMError("no key")

    monkeypatch.setattr(setup, "load", broken)
    page = Page()
    assert page.now["step"] == "failed" and page.now["problem"] == "no key"


def test_faces(sources):
    sources.saved_people = make_people(20)
    page = Page(knows=True).skip_all()
    assert page.now["step"] == "faces" and len(page.now["faces"]) == 6
    page.send("face", value=0)
    assert page.now["question"]["id"] == "exact_words"


def test_changing_who_reads_answers(sources):
    page = Page(reader="claude")
    assert page.now["reader"] == "claude"
    page.web.post(f"/api/games/{page.now['id']}/reader", json={"reader": "groq"})
    assert page.wait().now["reader"] == "groq"

    def moves(clue, question, typed):
        sources.reader.name = "claude"
        return {}

    sources.read_answer = moves
    page.send("answer", picks=[], typed="hmm")
    assert "Groq isn't answering, so Claude reads your answers now." in page.now["notes"]


def test_menu_of_readers(sources, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("ANSWER_PROVIDER", "")
    told = app.server.test_client().get("/api/setup").json
    assert [(r["id"], r["ready"]) for r in told["readers"]] == [("groq", False), ("claude", True)]
    assert told["reader"] == "claude"
    monkeypatch.setenv("FINDER_PUBLIC", "1")
    told = app.server.test_client().get("/api/setup").json
    assert not told["readers"]  # no Claude


def test_public_version_refuses_claude(sources, monkeypatch):
    monkeypatch.setenv("FINDER_PUBLIC", "1")
    monkeypatch.setenv("LLM_PROVIDER", "claude")
    assert "can't use Claude" in Page().now["problem"]


def test_pages_load_with_safety_rules():
    web = app.server.test_client()
    for path in ("/", "/privacy", "/web/app.js", "/web/style.css"):
        reply = web.get(path)
        assert reply.status_code == 200 and "default-src 'self'" in reply.headers["Content-Security-Policy"]
    assert web.get("/web/../app.py").status_code == 404
    assert web.get("/api/games/nope").status_code == 404
