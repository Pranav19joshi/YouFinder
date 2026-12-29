"""All reading and writing of the SQLite database."""

import json
import sqlite3
from dataclasses import astuple
from datetime import UTC, datetime, timedelta
from pathlib import Path

from finder.youtube import Video

DATABASE = Path(__file__).resolve().parent.parent / "data" / "finder.db"
KEEP_DAYS = 30  # YouTube's rule for saved data

# Deleting a video or person deletes its labels too (ON DELETE CASCADE).
TABLES = """
CREATE TABLE IF NOT EXISTS searches (
    phrase TEXT PRIMARY KEY, video_ids TEXT NOT NULL, fetched TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL,
    channel TEXT NOT NULL, channel_id TEXT NOT NULL, length INTEGER NOT NULL,
    upload_date TEXT NOT NULL, thumbnail TEXT NOT NULL,
    top_comments TEXT, fetched TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS video_labels (
    video_id TEXT NOT NULL REFERENCES videos ON DELETE CASCADE,
    question_id TEXT NOT NULL, option TEXT NOT NULL, sureness TEXT NOT NULL,
    PRIMARY KEY (video_id, question_id, option)
);
CREATE TABLE IF NOT EXISTS people (
    channel_id TEXT PRIMARY KEY, name TEXT NOT NULL, picture TEXT NOT NULL,
    fetched TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS people_labels (
    channel_id TEXT NOT NULL REFERENCES people ON DELETE CASCADE,
    question_id TEXT NOT NULL, option TEXT NOT NULL, sureness TEXT NOT NULL,
    PRIMARY KEY (channel_id, question_id, option)
);
CREATE TABLE IF NOT EXISTS games (
    id INTEGER PRIMARY KEY, clue TEXT NOT NULL, branch TEXT NOT NULL,
    answers TEXT NOT NULL, videos_shown TEXT NOT NULL, video_found TEXT,
    rounds INTEGER NOT NULL, questions INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS clue_phrases (
    key TEXT PRIMARY KEY, phrases TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS search_days (
    day TEXT PRIMARY KEY, used INTEGER NOT NULL
);
"""


def tidy(text: str) -> str:
    """So capitals and extra spaces don't make a search look new."""
    return " ".join(text.casefold().split())


class Store:
    def __init__(self, path: Path | str = DATABASE) -> None:
        self._db = sqlite3.connect(path)
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(TABLES)
        self.delete_old()

    def close(self) -> None:
        self._db.close()

    def delete_old(self, now: datetime | None = None) -> None:
        """Delete YouTube data that is 30 days old, with its labels."""
        limit = ((now or datetime.now(UTC)) - timedelta(days=KEEP_DAYS)).isoformat()
        with self._db:
            self._db.execute("DELETE FROM searches WHERE fetched <= ?", (limit,))
            self._db.execute("DELETE FROM videos WHERE fetched <= ?", (limit,))
            self._db.execute("DELETE FROM people WHERE fetched <= ?", (limit,))

    # Searches

    def search(self, phrase: str) -> list[str] | None:
        """The saved video ids, or None if this phrase hasn't been searched."""
        row = self._db.execute(
            "SELECT video_ids FROM searches WHERE phrase = ?", (tidy(phrase),)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def save_search(self, phrase: str, video_ids: list[str]) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO searches VALUES (?, ?, ?)",
                (tidy(phrase), json.dumps(video_ids), datetime.now(UTC).isoformat()),
            )

    def searches_used(self, day: str) -> int:
        row = self._db.execute("SELECT used FROM search_days WHERE day = ?", (day,)).fetchone()
        return row[0] if row else 0

    def count_search(self, day: str) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO search_days VALUES (?, 1) ON CONFLICT (day) DO UPDATE SET used = used + 1",
                (day,),
            )

    # Videos

    def videos(self, ids: list[str]) -> dict[str, Video]:
        """The saved videos among these ids, in the same order."""
        found = {}
        for video_id in ids:
            row = self._db.execute(
                "SELECT id, title, description, channel, channel_id, length, upload_date, thumbnail"
                " FROM videos WHERE id = ?",
                (video_id,),
            ).fetchone()
            if row:
                found[video_id] = Video(*row)
        return found

    def save_videos(self, videos: list[Video]) -> None:
        now = datetime.now(UTC).isoformat()
        with self._db:
            self._db.executemany(
                "INSERT OR IGNORE INTO videos VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)",
                [(*astuple(video), now) for video in videos],
            )

    # Claude's search phrases

    def phrases(self, key: str) -> list[str] | None:
        row = self._db.execute("SELECT phrases FROM clue_phrases WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_phrases(self, key: str, phrases: list[str]) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO clue_phrases VALUES (?, ?)", (key, json.dumps(phrases))
            )
