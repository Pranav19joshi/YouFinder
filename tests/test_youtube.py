"""Uses sample replies, so running the tests costs no searches."""

import asyncio
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
import requests

from finder import fetch, youtube
from finder.store import Store
from finder.youtube import LimitError, YouTube, YouTubeError, seconds, youtube_day


def video(video_id):
    return {
        "id": video_id,
        "snippet": {
            "title": f"Title {video_id}", "description": "", "channelTitle": "Channel",
            "channelId": "UC1", "publishedAt": "2020-05-06T07:08:09Z",
            "thumbnails": {"medium": {"url": "https://i.ytimg.com/x.jpg"}},
        },
        "contentDetails": {"duration": "PT1M5S"},
    }


def comment(text, video_id="v1"):
    return {"snippet": {"videoId": video_id, "topLevelComment": {"snippet": {"textDisplay": text}}}}


class Reply:
    def __init__(self, data, status=200):
        self.data, self.status_code, self.ok = data, status, status < 400

    def json(self):
        return self.data


def error(status, reason, message="Something"):
    return Reply({"error": {"message": message, "errors": [{"reason": reason}]}}, status)


@pytest.fixture
def web(monkeypatch):
    """Answers like YouTube. Set web.fail to an error for a resource."""

    class Web:
        calls, fail = [], {}

        def get(self, url, params, headers, timeout):
            resource = url.rsplit("/", 1)[1]
            self.calls.append((resource, params, headers))
            if resource in self.fail:
                return self.fail[resource]
            if resource == "search":  # each phrase finds "shared" and one of its own
                ids = ["shared", f"only-{params['q']}"]
                return Reply({"items": [{"id": {"videoId": i}} for i in ids]})
            if resource == "videos":
                return Reply({"items": [video(i) for i in params["id"].split(",")]})
            if resource == "commentThreads":
                return Reply({"items": [comment("first"), comment("second", "v2")]})
            if resource == "channels":
                return Reply({"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]})
            page = 2 if params.get("pageToken") else 1
            items = [{"contentDetails": {"videoId": f"p{page}-{n}"}} for n in range(50)]
            return Reply({"items": items, **({"nextPageToken": "next"} if page == 1 else {})})

        def count(self, resource):
            return sum(call[0] == resource for call in self.calls)

    web = Web()
    web.calls, web.fail = [], {}
    monkeypatch.setattr(youtube.requests, "get", web.get)
    return web


@pytest.fixture
def store():
    store = Store(":memory:")
    yield store
    store.close()


# youtube.py


@pytest.mark.parametrize("text, expected", [
    ("PT1M5S", 65), ("PT1H2M3S", 3723), ("P1DT1S", 86401), ("PT45S", 45), ("P0D", 0), ("", 0),
])
def test_length(text, expected):
    assert seconds(text) == expected


def test_day_changes_at_midnight_in_california():
    assert youtube_day(datetime(2026, 12, 29, 7, 59, tzinfo=UTC)) == "2026-12-28"
    assert youtube_day(datetime(2026, 12, 29, 8, 0, tzinfo=UTC)) == "2026-12-29"


def test_details_asks_for_50_at_a_time(web):
    videos = YouTube("key").details([f"v{n}" for n in range(120)])
    assert len(videos) == 120 and web.count("videos") == 3
    assert (videos[0].length, videos[0].upload_date) == (65, "2020-05-06")


def test_key_is_only_in_the_header(web):
    YouTube("my-key").search("x")
    _, params, headers = web.calls[0]
    assert "my-key" not in str(params) and headers["X-Goog-Api-Key"] == "my-key"


def test_comments_and_uploads(web):
    api = YouTube("key")
    assert api.top_comments("v1") == ["first", "second"]
    assert api.channel_comments("UC1", "to be fair") == [("v1", "first"), ("v2", "second")]
    assert len(api.uploads("UC1")) == 100
    assert len(api.uploads("UC1", count=30)) == 30


def test_comments_turned_off(web):
    web.fail["commentThreads"] = error(403, "commentsDisabled")
    assert YouTube("key").top_comments("v1") == []


@pytest.mark.parametrize("reply, kind, words", [
    (error(403, "quotaExceeded"), LimitError, "limit"),
    (error(400, "badRequest", "API key not valid. Please pass a valid API key."), YouTubeError, ".env"),
    (error(403, "accessNotConfigured"), YouTubeError, "Turn on"),
    (Reply(None, 500), YouTubeError, "500"),
])
def test_errors_are_plain(web, reply, kind, words):
    web.fail["search"] = reply
    with pytest.raises(kind, match=words):
        YouTube("key").search("x")


def test_no_internet_and_no_key(monkeypatch):
    def broken(*args, **kwargs):
        raise requests.ConnectionError("details")

    monkeypatch.setattr(youtube.requests, "get", broken)
    with pytest.raises(YouTubeError, match="internet"):
        YouTube("key").search("x")
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    with pytest.raises(YouTubeError, match="empty"):
        YouTube()


# fetch.py and store.py


def test_duplicates_removed_and_repeat_is_free(web, store):
    api = YouTube("key")
    first = fetch.find_videos(store, api, ["a", "b"])
    assert [v.id for v in first.videos] == ["shared", "only-a", "only-b -shorts"]
    assert first.new_searches == 2

    calls = len(web.calls)
    again = fetch.find_videos(store, api, [" A ", "b"])
    assert again.videos == first.videos and again.new_searches == 0
    assert len(web.calls) == calls
    assert store.searches_used(youtube_day()) == 2


def test_stops_at_the_daily_limit(web, store):
    api = YouTube("key")
    fetch.find_videos(store, api, ["a"])
    while store.searches_used(youtube_day()) < fetch.DAILY_SEARCHES:
        store.count_search(youtube_day())

    partial = fetch.find_videos(store, api, ["new", "a"])
    assert partial.limit_reached and len(partial.videos) == 2
    with pytest.raises(LimitError):
        fetch.find_videos(store, api, ["new"])
    assert web.count("search") == 1


def test_failed_search_is_counted_but_not_saved(web, store):
    web.fail["search"] = Reply(None, 500)
    with pytest.raises(YouTubeError):
        fetch.find_videos(store, YouTube("key"), ["a"])
    assert store.searches_used(youtube_day()) == 1
    assert store.search("a -shorts") is None


def test_old_data_and_its_labels_are_deleted(web, store):
    fetch.find_videos(store, YouTube("key"), ["a"])
    store._db.execute("INSERT INTO video_labels VALUES ('shared', 'mood', 'Funny', 'high')")
    now = datetime.now(UTC)

    store.delete_old(now + timedelta(days=29))
    assert store.search("a -shorts") and store.videos(["shared"])
    store.delete_old(now + timedelta(days=30, minutes=1))
    assert store.search("a -shorts") is None and not store.videos(["shared"])
    assert store._db.execute("SELECT count(*) FROM video_labels").fetchone() == (0,)


def test_one_row_per_label(store):
    store._db.execute("PRAGMA foreign_keys = OFF")
    add = "INSERT INTO video_labels VALUES ('v', 'looks', ?, 'high')"
    store._db.execute(add, ("Glasses",))
    store._db.execute(add, ("Long hair",))
    with pytest.raises(sqlite3.IntegrityError):
        store._db.execute(add, ("Glasses",))


def test_odd_characters_are_safe(web, store):
    phrase = "it's'); DROP TABLE videos; -- चिड़ियाघर"
    fetch.search(store, YouTube("key"), phrase)
    assert store.search(phrase) == ["shared", f"only-{phrase}"]


def test_phrases_are_reused_until_the_answers_change(monkeypatch, store):
    made = []

    async def fake(provider, clue, answers, count, used):
        made.append(answers)
        return [f"phrase {len(made)}"]

    monkeypatch.setattr(fetch, "make_phrases", fake)

    def get(clue, answers=None):
        return asyncio.run(fetch.get_phrases(store, None, clue, answers))

    assert get("A clue") == get("a  clue") == ["phrase 1"]
    assert get("a clue", {"Where was it?": "Street"}) == ["phrase 2"]


@pytest.mark.parametrize("width, height, length, date, expected", [
    (405, 720, 40, "2023-01-01", True), (720, 720, 170, "2025-01-01", True),
    (405, 720, 170, "2023-01-01", False), (405, 720, 200, "2025-01-01", False),
    (1280, 720, 16, "2010-07-09", False), (0, 0, 20, "2025-01-01", False),
])
def test_what_counts_as_a_short(width, height, length, date, expected):
    assert youtube.is_short(width, height, length, date) == expected


def test_every_other_search_avoids_shorts():
    assert fetch.avoid_shorts(["a", "b", "c", "d"]) == ["a", "b -shorts", "c", "d -shorts"]
    assert fetch.avoid_shorts(["a"]) == ["a -shorts"]
    assert fetch.avoid_shorts(["red shorts"]) == ["red shorts"]


def test_shorts_are_left_out(store, monkeypatch):
    api = YouTube("key")
    made = [youtube.Video(i, i, "", "C", "UC1", 30, "2025-01-01", "", short=i == "s") for i in ("a", "s")]
    asked = []
    monkeypatch.setattr(api, "details", lambda ids: asked.append(ids) or [v for v in made if v.id in ids])
    assert [v.id for v in fetch.get_videos(store, api, ["a", "s"])] == ["a"]
    fetch.get_videos(store, api, ["a", "s"])
    assert asked == [["a", "s"], []]  # a known Short isn't asked about again


def test_older_database_is_checked_for_shorts(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(youtube_tables().replace(", short INTEGER", ""))
    row = "INSERT INTO videos VALUES (?, 't', '', 'c', 'u', ?, '2025-01-01', '', '[\"hi\"]', ?)"
    now = datetime.now(UTC).isoformat()
    old.executemany(row, [("brief", 30, now), ("long", 900, now)])
    old.commit()
    old.close()
    store = Store(path)
    assert list(store.videos(["brief", "long"])) == ["long"]  # only the brief one needs checking
    store.save_videos([youtube.Video("brief", "t", "", "c", "u", 30, "2025-01-01", "")])
    assert "brief" in store.videos(["brief"]) and store.comments("brief") == ["hi"]
    store.close()


def youtube_tables():
    from finder.store import TABLES

    return TABLES
