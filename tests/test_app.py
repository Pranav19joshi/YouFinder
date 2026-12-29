"""Clicks through the web page with fake sources."""

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from finder import setup, shortlist, youtube
from finder.llm.base import LLMError
from tests.test_game import BOOK, FakeSources, make_people


@pytest.fixture
def sources(monkeypatch):
    sources = FakeSources()
    monkeypatch.setattr(setup, "load", lambda shortlist: (sources, BOOK))
    monkeypatch.setattr(shortlist, "load_model", lambda: None)
    st.cache_resource.clear()
    st.cache_data.clear()
    return sources


def click(app, label):
    next(b for b in app.button if b.label == label).click()
    app.run()
    assert not app.exception
    return app


def start(knows="No"):
    app = AppTest.from_file("../app.py", default_timeout=20).run()
    app.text_area[0].input("a man falls off a boat")
    app.radio[0].set_value(knows)
    return click(app, "Find it")


def answer_all(app):
    while any(b.label == "Not sure" for b in app.button):
        click(app, "Not sure")
    return app


def test_whole_game(sources):
    app = start()
    assert app.header[0].value == "What was going on?"
    answer_all(app)
    assert app.header[0].value == "Is it one of these?"
    click(app, "None of these")
    assert app.header[0].value == "Any exact words you remember?"
    click(app, "Skip")
    answer_all(app)
    click(app, "Yes, this is it")
    assert app.header[0].value == "Found it"
    click(app, "Look for another video")
    assert app.title[0].value == "Video Finder"


def test_empty_clue():
    app = AppTest.from_file("../app.py", default_timeout=20).run()
    click(app, "Find it")
    assert app.warning[0].value == "Describe the video first."


def test_error_is_plain_and_can_be_retried(sources):
    def broken(*args):
        raise LLMError("Claude's plan limit is used up for now.")

    working, sources.search = sources.search, broken
    app = start()
    assert app.error[0].value == "Claude's plan limit is used up for now."
    sources.search = working
    click(app, "Try again")
    assert app.header[0].value == "What was going on?" and not app.error


def test_refresh_keeps_the_game(sources):
    app = click(start(), "Prank")
    fresh = AppTest.from_file("../app.py", default_timeout=20)
    fresh.query_params["game"] = app.query_params["game"]
    fresh.run()
    assert fresh.header[0].value == "What language did you hear?"


def test_faces(sources):
    sources.saved_people = make_people(20)
    app = start("Yes")
    click(app, "Skip")
    answer_all(app)
    assert app.header[0].value == "Do you see them here?"
    click(app, next(b.label for b in app.button if b.label.startswith("Person")))
    assert app.header[0].value == "Any exact words you remember?"


def test_faces_without_a_picture_show_an_initial(sources, monkeypatch):
    sources.saved_people = make_people(20)
    for person in sources.saved_people:
        person.picture = "https://example.test/broken.jpg"
    asked = []
    monkeypatch.setattr(youtube, "load_picture", lambda url: asked.append(url))
    app = answer_all(click(start("Yes"), "Skip"))
    assert app.header[0].value == "Do you see them here?" and asked


def test_public_version_refuses_claude(sources, monkeypatch):
    monkeypatch.setenv("FINDER_PUBLIC", "1")
    monkeypatch.setenv("LLM_PROVIDER", "claude")
    assert "can't use Claude" in start().error[0].value
