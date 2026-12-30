"""All reading and writing of the SQLite database."""

import json
import sqlite3
from dataclasses import astuple
from datetime import UTC, datetime, timedelta
from pathlib import Path

from finder.youtube import Channel, Video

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
    top_comments TEXT, fetched TEXT NOT NULL, short INTEGER
);
CREATE TABLE IF NOT EXISTS video_labels (
    video_id TEXT NOT NULL REFERENCES videos ON DELETE CASCADE,
    question_id TEXT NOT NULL, option TEXT NOT NULL, sureness TEXT NOT NULL,
    PRIMARY KEY (video_id, question_id, option)
);
CREATE TABLE IF NOT EXISTS labelled (
    video_id TEXT PRIMARY KEY REFERENCES videos ON DELETE CASCADE, version TEXT NOT NULL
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
        self._db = sqlite3.connect(path, check_same_thread=False)  # each step runs in its own thread
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(TABLES)
        self._add_shorts()
        self.delete_old()

    def _add_shorts(self) -> None:
        """For a database from before Shorts were left out. NULL means "ask YouTube again"."""
        if "short" not in [row[1] for row in self._db.execute("PRAGMA table_info(videos)")]:
            with self._db:
                self._db.execute("ALTER TABLE videos ADD COLUMN short INTEGER")
                self._db.execute("UPDATE videos SET short = 0 WHERE length > 180")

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
                "SELECT id, title, description, channel, channel_id, length, upload_date, thumbnail, short"
                " FROM videos WHERE id = ? AND short IS NOT NULL",
                (video_id,),
            ).fetchone()
            if row:
                found[video_id] = Video(*row[:-1], short=bool(row[-1]))
        return found

    def save_videos(self, videos: list[Video]) -> None:
        now = datetime.now(UTC).isoformat()
        with self._db:
            self._db.executemany(
                "INSERT INTO videos VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)"
                " ON CONFLICT (id) DO UPDATE SET short = excluded.short",
                [(*astuple(video)[:-1], now, video.short) for video in videos],
            )

    def comments(self, video_id: str) -> list[str] | None:
        """None when they haven't been fetched yet."""
        row = self._db.execute("SELECT top_comments FROM videos WHERE id = ?", (video_id,)).fetchone()
        return json.loads(row[0]) if row and row[0] is not None else None

    def save_comments(self, video_id: str, comments: list[str]) -> None:
        with self._db:
            self._db.execute(
                "UPDATE videos SET top_comments = ? WHERE id = ?", (json.dumps(comments), video_id)
            )

    # Labels: {question id: [(option, sureness), ...]}

    def labels(self, video_id: str, version: str) -> dict[str, list[tuple[str, str]]] | None:
        """None when the video wasn't labelled with this version of the questions and prompt."""
        if not self._db.execute(
            "SELECT 1 FROM labelled WHERE video_id = ? AND version = ?", (video_id, version)
        ).fetchone():
            return None
        labels = {}
        for qid, option, sureness in self._db.execute(
            "SELECT question_id, option, sureness FROM video_labels WHERE video_id = ?", (video_id,)
        ):
            labels.setdefault(qid, []).append((option, sureness))
        return labels

    def save_labels(self, video_id: str, labels: dict[str, list[tuple[str, str]]], version: str) -> None:
        rows = [(video_id, qid, *label) for qid, some in labels.items() for label in some]
        with self._db:
            self._db.execute("DELETE FROM video_labels WHERE video_id = ?", (video_id,))
            self._db.executemany("INSERT INTO video_labels VALUES (?, ?, ?, ?)", rows)
            self._db.execute("INSERT OR REPLACE INTO labelled VALUES (?, ?)", (video_id, version))

    # People

    def channel(self, channel_id: str) -> Channel | None:
        row = self._db.execute(
            "SELECT channel_id, name, picture FROM people WHERE channel_id = ?", (channel_id,)
        ).fetchone()
        return Channel(*row) if row else None

    def save_person(self, channel: Channel, labels: dict[str, list[tuple[str, str]]]) -> None:
        rows = [(channel.id, qid, *label) for qid, some in labels.items() for label in some]
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO people VALUES (?, ?, ?, ?)",
                (channel.id, channel.name, channel.picture, datetime.now(UTC).isoformat()),
            )
            self._db.execute("DELETE FROM people_labels WHERE channel_id = ?", (channel.id,))
            self._db.executemany("INSERT INTO people_labels VALUES (?, ?, ?, ?)", rows)

    def people(self) -> list[tuple[Channel, dict[str, list[tuple[str, str]]]]]:
        """Everyone saved, with their labels."""
        labels = {}
        for channel_id, qid, option, sureness in self._db.execute("SELECT * FROM people_labels"):
            labels.setdefault(channel_id, {}).setdefault(qid, []).append((option, sureness))
        rows = self._db.execute("SELECT channel_id, name, picture FROM people").fetchall()
        return [(Channel(*row), labels.get(row[0], {})) for row in rows]

    # Finished games

    def save_game(
        self, clue: str, branch: str, answers: dict, shown: list[str], found: str | None,
        rounds: int, questions: int,
    ) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO games (clue, branch, answers, videos_shown, video_found, rounds, questions)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (clue, branch, json.dumps(answers), json.dumps(shown), found, rounds, questions),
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
