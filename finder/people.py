"""Works out who the user half remembers: suggest, ask, then show six faces.

Rebuild the list of well-known creators: uv run python -m finder.people --build
"""

import asyncio
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel

from finder import scoring
from finder.labels import Labels, label_items
from finder.llm.base import LLMProvider, ask, load_prompt
from finder.questions import Question, QuestionBook, load_questions

START_FILE = Path(__file__).resolve().parent.parent / "data" / "people_start.json"
START_COUNT = 200
MAX_SUGGESTED = 20
FACES = 6
MAX_REJECTED = 2  # face sets, before giving up on finding the person
# Against 1 for someone who is only on the saved list.
FIRST_WEIGHT = 60  # Claude's likeliest guess
LAST_WEIGHT = 10  # its last guess, or someone who only fits the typed name

# The name question comes first and isn't scored, so this makes five in all.
SETTINGS = {**scoring.SETTINGS, "show_count": FACES, "min_questions": 2, "max_questions": 4}


@dataclass
class Person:
    name: str
    handle: str = ""
    labels: Labels = field(default_factory=dict)
    channel_id: str = ""
    picture: str = ""

    @property
    def key(self) -> str:
        return letters(self.name)

    @property
    def aliases(self) -> set[str]:
        """Every way to write them: "KSI (Olajide Olatunji)" is also just "KSI"."""
        parts = [self.name, *re.split(r"[()/]", self.name), self.handle]
        return {letters(part) for part in parts if len(letters(part)) >= 3} | {self.key}


def letters(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def by_alias(people: list[Person]) -> dict[str, Person]:
    index = {}
    for person in people:
        for alias in person.aliases:
            index.setdefault(alias, person)
    return index


def same_person(person: Person, index: dict[str, Person]) -> Person | None:
    return next((index[alias] for alias in person.aliases if alias in index), None)


class Suggestion(BaseModel):
    name: str
    handle: str


class Suggestions(BaseModel):
    people: list[Suggestion]


async def suggest(provider: LLMProvider, clue: str, name: str = "") -> list[Person]:
    """Claude's guesses from the clue, most likely first, without labels."""
    text = f"Clue: {clue}" + (f"\nPart of the name: {name}" if name else "")
    answer = await ask(provider, load_prompt("suggest_people"), text, Suggestions)
    people = [Person(p.name.strip(), p.handle.strip().lstrip("@")) for p in answer.people]
    return [p for p in people if p.key][:MAX_SUGGESTED]


def person_questions(book: QuestionBook) -> list[Question]:
    """The questions people are labelled with."""
    return [q for q in book.questions.values() if q.scores == "person" and q.type != "faces"]


async def label_people(provider: LLMProvider, book: QuestionBook, people: list[Person]) -> None:
    labels = await label_items(
        provider, "label_people", person_questions(book), [p.name for p in people]
    )
    for person, found in zip(people, labels):
        person.labels = found


def load_start_people(path: Path = START_FILE) -> list[Person]:
    if not path.exists():
        return []
    rows = json.loads(path.read_text(encoding="utf-8"))
    return [
        Person(r["name"], r["handle"], {q: [tuple(x) for x in some] for q, some in r["labels"].items()})
        for r in rows
    ]


class PeopleRound:
    """The part of a game that looks for the person. Only does the scoring."""

    def __init__(self, book: QuestionBook, suggested: list[Person], saved: list[Person], name: str = "") -> None:
        self.people = {p.key: p for p in [*suggested, *saved]}
        weights = dict.fromkeys(self.people, 1)
        typed = letters(name)
        if len(typed) >= 3:
            weights |= {key: LAST_WEIGHT for key in self.people if typed in key}
        step = (FIRST_WEIGHT - LAST_WEIGHT) / MAX_SUGGESTED
        for place, person in reversed(list(enumerate(suggested))):
            weights[person.key] = FIRST_WEIGHT - step * place
        self.scores = scoring.start_scores(weights)
        order = [q for q in book.branch("knows_someone") if q.scores == "person" and q.type != "faces"]
        self.left = {q.id: q for q in order}
        self.asked = 0  # since the last faces
        self.rejected_sets = 0

    def next(self) -> Question | list[Person]:
        """The next question, or the faces to show. No faces means give up."""
        choices = {q.id: scoring.box_tables(q, self._labels()) for q in self.left.values()}
        best, gain = scoring.best_box_question(self.scores, choices)
        step = scoring.next_step(self.scores, self.asked, gain, True, SETTINGS)
        if step == "ask" and best:
            first = self.rejected_sets == 0 and self.asked < SETTINGS["min_questions"]
            return next(iter(self.left.values())) if first else self.left[best]
        return [self.people[key] for key, _ in scoring.top(self.scores, FACES)]

    def answer(self, question: Question, picks: list[str] | dict[str, float]) -> None:
        self.left.pop(question.id)
        self.asked += 1
        for labels, option, n in scoring.box_updates(question, self._labels(), picks):
            self.scores = scoring.update(self.scores, labels, option, n)

    def reject(self, faces: list[Person]) -> bool:
        """Returns False when it's time to stop looking for the person."""
        self.scores = scoring.remove_rejected(self.scores, {p.key for p in faces})
        self.rejected_sets += 1
        self.asked = 0
        return self.rejected_sets < MAX_REJECTED

    def _labels(self) -> dict[str, Labels]:
        return {key: person.labels for key, person in self.people.items()}


async def build() -> None:
    """Ask Claude for well-known creators, label them and save the list."""
    from finder.llm.providers import make_provider

    provider, book = make_provider(), load_questions()
    kinds = [
        "gaming and streaming", "comedy, pranks and challenges", "podcasts, interviews and news",
        "vlogs, travel, food, fitness and lifestyle", "education, science and tech",
        "music, films, sport and memes, for people often seen in YouTube clips",
        "creators from India, Pakistan and Bangladesh",
        "creators from Europe who aren't British, and from Latin America",
        "creators from the UK, Ireland, Australia and New Zealand",
        "creators from East and South-East Asia, the Middle East and Africa",
    ]
    prompt = (
        "List 28 of the best-known YouTube creators and internet personalities for the area you are given."
        " Only real people or groups you are certain about, with varied audiences and years."
        " `handle` is their YouTube handle without the @. Leave it empty if you aren't sure of it."
    )
    lists = await asyncio.gather(*(ask(provider, prompt, kind, Suggestions) for kind in kinds))
    people = {}
    for row in zip(*(answer.people for answer in lists)):  # takes one from each area in turn
        for p in row:
            person = Person(p.name.strip(), p.handle.strip().lstrip("@"))
            if not same_person(person, by_alias(list(people.values()))):
                people[person.key] = person
    chosen = [p for key, p in people.items() if key][:START_COUNT]
    await label_people(provider, book, chosen)
    rows = [{"name": p.name, "handle": p.handle, "labels": p.labels} for p in chosen if p.labels]
    lines = ",\n".join("  " + json.dumps(row, ensure_ascii=False) for row in rows)
    START_FILE.write_text(f"[\n{lines}\n]\n", encoding="utf-8", newline="\n")
    print(f"Saved {len(rows)} people to {START_FILE.name}.")


if __name__ == "__main__":
    if sys.argv[1:] != ["--build"]:
        sys.exit(__doc__)
    load_dotenv()
    asyncio.run(build())
