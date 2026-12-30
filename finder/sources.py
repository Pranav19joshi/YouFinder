"""Everything a game needs from outside: Claude, YouTube, the database and the shortlist.

The game only talks to this class, so tests can replace it with a fake.
"""

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from finder import fetch
from finder.labels import Labels, describe, label_items, version
from finder.llm.base import LLMProvider
from finder.people import Person, by_alias, label_people, load_start_people, same_person, suggest
from finder.questions import Question, QuestionBook
from finder.reader import Reader
from finder.shortlist import Shortlist
from finder.store import Store
from finder.youtube import Channel, Video, YouTube, youtube_day

THREADS = 8  # calls to YouTube at the same time


class Sources:
    def __init__(
        self, book: QuestionBook, store: Store, youtube: YouTube,
        make_provider: Callable[[], LLMProvider], shortlist: Shortlist,
        reader: Reader | None = None,
    ) -> None:
        self._book = book
        self._store = store
        self._youtube = youtube
        # A new one each time, because Gemini's can't be used by two asyncio.run() calls.
        self._make_provider = make_provider
        self.reader = reader or Reader([""], lambda name: make_provider())
        self._shortlist = shortlist
        self._video_questions = [q for q in book.questions.values() if q.scores == "video"]

    # Videos

    def search(self, clue: str, answers: dict[str, str], count: int, used: list[str]) -> tuple[list[str], fetch.Found]:
        """Claude's new phrases, and the videos they find."""
        phrases = asyncio.run(
            fetch.get_phrases(self._store, self._make_provider(), clue, answers, count, used)
        )
        return phrases, fetch.find_videos(self._store, self._youtube, phrases)

    def plain_search(self, clue: str) -> list[Video]:
        """What YouTube gives for the clue itself. Only the evaluation uses this."""
        ids, _ = fetch.search(self._store, self._youtube, clue)
        return fetch.get_videos(self._store, self._youtube, ids)

    def saved_videos(self, ids: list[str]) -> list[Video]:
        return list(self._store.videos(ids).values())

    def searches_left(self) -> int:
        return fetch.DAILY_SEARCHES - self._store.searches_used(youtube_day())

    def shortlist(
        self, queries: list[str], videos: list[Video], keep: int, places: dict[str, int]
    ) -> dict[str, float]:
        return self._shortlist.best(queries, videos, keep, places)

    def similar(self, video: Video, others: list[Video]) -> dict[str, float]:
        return self._shortlist.similar(video, others)

    def comments(self, videos: list[Video]) -> dict[str, list[str]]:
        saved = {v.id: self._store.comments(v.id) for v in videos}
        missing = [video_id for video_id, comments in saved.items() if comments is None]
        with ThreadPoolExecutor(THREADS) as pool:
            for video_id, comments in zip(missing, pool.map(self._youtube.top_comments, missing)):
                self._store.save_comments(video_id, comments)
                saved[video_id] = comments
        return saved

    def labels(self, videos: list[Video], comments: dict[str, list[str]]) -> dict[str, Labels]:
        """Saved labels, or new ones from Claude."""
        now = version("label_videos", self._video_questions)
        labels = {v.id: self._store.labels(v.id, now) for v in videos}
        missing = [v for v in videos if labels[v.id] is None]
        if missing:
            texts = [describe(v, comments.get(v.id, [])) for v in missing]
            found = asyncio.run(
                label_items(self._make_provider(), "label_videos", self._video_questions, texts)
            )
            for video, some in zip(missing, found):
                self._store.save_labels(video.id, some, now)
                labels[video.id] = some
        return labels

    def read_answer(self, clue: str, question: Question, typed: str) -> dict[str, float]:
        """The options a typed answer means, as {option: chance}."""
        return self.reader.read(clue, question, typed)

    def save_game(self, *args) -> None:
        self._store.save_game(*args)

    # People

    def people(self, clue: str, name: str) -> tuple[list[Person], list[Person]]:
        """People who fit the clue, and everyone else who is saved."""
        saved = load_start_people()
        for channel, labels in self._store.people():
            person = Person(channel.name, "", labels, channel.id, channel.picture)
            known = same_person(person, by_alias(saved))
            if known:
                known.channel_id, known.picture = channel.id, channel.picture
            else:
                saved.append(person)
        index = by_alias(saved)

        async def find() -> list[Person]:
            provider = self._make_provider()
            suggested, new = {}, []
            for person in await suggest(provider, clue, name):
                known = same_person(person, index)
                if not known:
                    known = person
                    new.append(person)
                    index.update({alias: person for alias in person.aliases if alias not in index})
                suggested.setdefault(known.key, known)
            if new:
                await label_people(provider, self._book, new)
            return list(suggested.values())

        return asyncio.run(find()), saved

    def add_pictures(self, people: list[Person]) -> None:
        """Find these people's channels. Someone without one is still shown, by name."""

        def find(person: Person) -> Channel | None:
            return self._youtube.channel(handle=person.handle)

        missing = [p for p in people if not p.channel_id and p.handle]
        with ThreadPoolExecutor(THREADS) as pool:
            for person, channel in zip(missing, pool.map(find, missing)):
                if channel and same_name(person, channel):
                    self._keep(person, channel)

    def find_channel(self, person: Person) -> bool:
        """For someone whose handle didn't work. Uses one search."""
        if not person.channel_id:
            fetch.spend_search(self._store)
            channel_id = self._youtube.search_channel(person.name)
            channel = self._youtube.channel(channel_id=channel_id) if channel_id else None
            if channel:
                self._keep(person, channel)
        return bool(person.channel_id)

    def _keep(self, person: Person, channel: Channel) -> None:
        person.channel_id, person.picture = channel.id, channel.picture
        self._store.save_person(Channel(channel.id, person.name, channel.picture), person.labels)

    def channel_videos(self, person: Person, words: str) -> tuple[list[Video], dict[str, list[str]]]:
        """The channel's newest videos, plus any whose comments contain the words."""
        quotes: dict[str, list[str]] = {}
        if words:
            for video_id, comment in self._youtube.channel_comments(person.channel_id, words):
                quotes.setdefault(video_id, []).append(comment)
        ids = [*quotes, *self._youtube.uploads(person.channel_id)]
        return fetch.get_videos(self._store, self._youtube, ids), quotes


def same_name(person: Person, channel: Channel) -> bool:
    """Claude can get a handle wrong, so the channel's name must look right too."""
    name = Person(channel.name).key
    words = [Person(word).key for word in person.name.split()]
    return person.key in name or name in person.key or any(len(w) > 3 and w in name for w in words)
