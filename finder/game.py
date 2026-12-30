"""Runs one game. Has no web page, terminal or API code in it.

Call game.start(), then look at game.step to see what to do next:
  "question": game.question     -> answer()
  "faces":    game.faces        -> pick_face() or reject_faces()
  "videos":   game.shown        -> accept() or reject()
  "retry":    a call failed    -> retry()
  "over":     game.found is the video's id, or None
game.notes holds messages for the user about the last step. While a call runs, game.status says what is
happening.
"""

import math
import re
from dataclasses import dataclass, field
from datetime import date

from finder import scoring
from finder.labels import Labels
from finder.llm.base import LLMError
from finder.people import PeopleRound, Person
from finder.questions import Question, QuestionBook
from finder.scoring import NOT_IN_LIST, NOT_SURE
from finder.youtube import Video

MAX_ROUNDS = 5
MAX_QUESTIONS = 20  # in the whole game
KEEP_FIRST = 40  # videos labelled at the start
KEEP_LATER = 20  # and after each new search
FIRST_SEARCHES = 4
PERSON_SEARCHES = 2  # as well as looking through the person's channel
LATER_SEARCHES = 2
MAX_EARLY = 2  # early searches in a game
SPREAD = 0.1  # how much closeness to the clue matters at the start; smaller means more
SAME_CLIP = 0.92  # videos closer than this are treated as copies of one clip
SHORT = 180  # seconds
LIKELY = 0.5  # a typed answer counts as an option it fits this well
UNLIKELY = 0.02  # for a video uploaded after the user saw it
DAYS_AGO = {"This month": 0, "This year": 30, "1-3 years ago": 365, "4 or more years ago": 4 * 365}
TIMESTAMP = re.compile(r"\b\d{1,2}:\d{2}\b")


@dataclass
class Answer:
    question: Question
    picks: list[str]
    detail: str = ""  # what they typed
    trust: float = 1.0
    chances: dict[str, float] | None = None  # how a typed answer was read, or None if it wasn't

    @property
    def scored(self) -> list[str] | dict[str, float]:
        """What the scoring uses."""
        return self.picks if self.chances is None else self.chances

    @property
    def text(self) -> str:
        """What Claude is told. Empty when they weren't sure."""
        if self.chances is not None:  # their own words say more than the options
            return self.detail
        picks = [p for p in self.picks if p not in (NOT_SURE, "Something else")]
        return ", ".join([*picks, *([self.detail] if self.detail else [])])


@dataclass
class Shown:
    video: Video
    score: float
    reason: str


def plain(text: str) -> str:
    """Lower case, without punctuation, to compare quotes."""
    return " ".join("".join(c if c.isalnum() else " " for c in text.casefold().replace("'", "")).split())


def quote_factor(words: str, comments: list[str]) -> int:
    """3 when a comment quotes the words, 5 when it has a timestamp as well."""
    wanted = f" {plain(words)} "
    if len(wanted.split()) < 2:  # one word matches too much
        return 1
    quotes = [c for c in comments if wanted in f" {plain(c)} "]
    if not quotes:
        return 1
    return 5 if any(TIMESTAMP.search(c) for c in quotes) else 3


@dataclass
class Game:
    sources: object  # sources.Sources, or a fake in tests
    book: QuestionBook
    clue: str
    knows_someone: bool = False

    step: str = "new"
    question: Question | None = None
    faces: list[Person] = field(default_factory=list)
    shown: list[Shown] = field(default_factory=list)
    found: str | None = None
    person: Person | None = None
    notes: list[str] = field(default_factory=list)
    status: str = ""
    round: int = 1
    asked: int = 0  # questions in the whole game
    scores: dict[str, float] = field(default_factory=lambda: {NOT_IN_LIST: 1.0})
    videos: dict[str, Video] = field(default_factory=dict)
    answers: dict[str, Answer] = field(default_factory=dict)
    fetched: set[str] = field(default_factory=set)  # every video a search returned

    def __post_init__(self) -> None:
        self._labels: dict[str, Labels] = {}
        self._comments: dict[str, list[str]] = {}
        self._phrases: list[str] = []
        self._rejected: set[str] = set()
        self._all_shown: list[str] = []
        self._quoted: set[str] = set()
        self._hint = ""  # the title of a video that was close
        self._asked_now = 0  # scored questions in this round
        self._searched_now = False
        self._early = 0
        self._after = None  # what to do once the current question is answered
        self._todo = None  # the last step that was started, for retry()
        self._people: PeopleRound | None = None
        self._skip_fixed = self.knows_someone

    # What the user does

    def start(self) -> None:
        if self.knows_someone:
            self._ask(self.book.questions["name"], self._find_people)
        else:
            self._do(self._search_first)

    def retry(self) -> None:
        """Repeat the step that failed. Every answer is kept."""
        assert self.step == "retry"
        self.notes = []
        self._do(self._todo)

    def _do(self, action) -> None:
        """Run a step that can fail, and remember it. An inner step replaces an outer one."""
        self._todo = action
        try:
            action()
        except Exception:
            self.step = "retry"
            raise

    def answer(self, picks: list[str], detail: str = "") -> None:
        """picks: the chosen options. detail: typed text, which is matched to the options if needed."""
        assert self.step == "question"
        self.notes = []
        question, after = self.question, self._after
        given = Answer(question, [p for p in picks if p in question.options], detail.strip())
        if self._needs_reading(given):
            self._read(given)
        self.answers[question.id] = given
        self.asked += 1
        self.question = self._after = None

        if question.scores == "person":
            self._people.answer(question, given.scored)
        elif question.scores in ("video", "facts"):
            self._asked_now += 1
            for update in self._updates(given, list(self.scores)):
                self.scores = scoring.update(self.scores, *update)
        elif question.id == "exact_words":
            self._boost_quotes(list(self.videos))
        self._do(after or self._continue)

    @staticmethod
    def _needs_reading(given: Answer) -> bool:
        """Typed words on a scored question. A tapped option is already clear."""
        if not given.detail or given.question.type == "typed" or given.question.scores == "words":
            return False
        return given.question.type == "pick any" or given.picks in ([], ["Something else"])

    def _read(self, given: Answer) -> None:
        """Match the typed words to the options, and tell the user how they were understood."""
        self.status = "Reading your answer"
        try:
            chances = self.sources.read_answer(self.clue, given.question, given.detail)
        except LLMError as e:
            self.notes.append(f"I couldn't match that to the options, so I'll only use it for searching. ({e})")
            chances = {}
        else:
            likely = sorted(chances.items(), key=lambda pair: -pair[1])[:3]
            understood = ", ".join(f"{option} ({chance:.0%})" for option, chance in likely)
            self.notes.append(
                f"I took “{given.detail}” as: {understood}." if understood
                else f"“{given.detail}” doesn't fit the options, so I'll use it for searching."
            )
        given.chances = chances | {p: 1.0 for p in given.picks if p != "Something else"}  # ticked boxes are certain
        given.picks = [o for o, chance in given.chances.items() if chance >= LIKELY]

    def pick_face(self, person: Person) -> None:
        assert self.step == "faces"
        self.notes = []
        self.person, self._people = person, None
        if "exact_words" not in self.answers and self.asked < MAX_QUESTIONS:
            self._ask(self.book.questions["exact_words"], self._search_person)
        else:
            self._do(self._search_person)

    def reject_faces(self) -> None:
        assert self.step == "faces"
        self.notes = []
        if self._people.reject(self.faces):
            self._do(self._continue_people)
        else:
            self._give_up_on_person()

    def accept(self, video_id: str) -> None:
        assert self.step == "videos"
        self._finish(video_id)

    @property
    def can_show(self) -> bool:
        """Whether the user can skip the other questions and see the videos now."""
        return self.step == "question" and bool(self.videos) and self._after is None

    def show_now(self) -> None:
        assert self.can_show
        self.notes = []
        self.question = None
        self._do(self._show)

    @property
    def progress(self) -> float:
        """How near the five videos are, from 0 to 1."""
        if self._people:
            return min(1, self._people.asked / 4)
        limits = scoring.SETTINGS
        shown = sum(score for _, score in scoring.top(self.scores, limits["show_count"]))
        sure = min(shown / limits["show_at"], self._asked_now / limits["min_questions"])
        return min(1, max(sure, self._asked_now / limits["max_questions"]))

    def reject(self, close_to: str | None = None, wrong_kind: bool = False) -> None:
        """None of the five. close_to: one that was nearly right."""
        assert self.step == "videos"
        self.notes = []
        if close_to:
            self._raise_similar(close_to)
        if wrong_kind:
            self._trust_kind_less()
        rejected = {s.video.id for s in self.shown}
        self._rejected |= rejected
        self.scores = scoring.remove_rejected(self.scores, rejected)
        self._next_round()

    # Rounds

    def _continue(self) -> None:
        """Ask, search or show, whichever the scores call for."""
        while True:
            choices = {} if self.asked >= MAX_QUESTIONS else self._choices()
            best, gain = scoring.best_box_question(self.scores, choices)
            searched = self._searched_now or self._early >= MAX_EARLY
            step = scoring.next_step(self.scores, self._asked_now, gain, searched)
            if step == "search again":
                self._early += 1
                self._searched_now = True
                self._search(1, KEEP_LATER)
                continue
            fixed = self._fixed_question()
            if step == "ask" and (fixed or best) and self.asked < MAX_QUESTIONS:
                self._ask(fixed or self.book.questions[best])
            else:
                self._show()
            return

    def _fixed_question(self) -> Question | None:
        """The first three questions of the "knows nobody" branch."""
        if self._skip_fixed or not self.videos:
            return None
        first = self.book.branch("knows_nobody")[: self.book.always_first]
        return next((q for q in first if q.id not in self.answers), None)

    def _ask(self, question: Question, after=None) -> None:
        self.step, self.question, self._after = "question", question, after

    def _show(self) -> None:
        best = scoring.top(self.scores, scoring.SETTINGS["show_count"])
        if not best:
            self.notes.append("I found no new videos to show.")
            self._next_round()
            return
        best = self._originals_first(best)
        self.shown = [Shown(self.videos[i], score, self._reason(i)) for i, score in best]
        self._all_shown += [i for i, _ in best]
        self.step = "videos"

    def _next_round(self) -> None:
        if self.round >= MAX_ROUNDS:
            self._finish(None)
            return
        self.round += 1
        self._asked_now = 0
        self._searched_now = False
        branch = "knows_someone" if self.person else "knows_nobody"
        words = [
            q for q in self.book.branch(branch)
            if q.scores == "words" and q.id not in self.answers and q.id != "name"
        ]
        if words and self.asked < MAX_QUESTIONS:
            self._ask(words[0], self._search_later)
        else:
            self._do(self._search_later)

    def _search_first(self) -> None:
        self._search(FIRST_SEARCHES, KEEP_FIRST)
        self._do(self._continue)

    def _search_later(self) -> None:
        self._search(LATER_SEARCHES, KEEP_LATER)
        self._do(self._continue)

    def _finish(self, found: str | None) -> None:
        self.step, self.found = "over", found
        answers = {
            qid: {"typed": a.detail, "read_as": a.chances} if a.chances is not None else a.text or NOT_SURE
            for qid, a in self.answers.items()
        }
        branch = "knows_someone" if self.knows_someone else "knows_nobody"
        self.sources.save_game(
            self.clue, branch, answers, self._all_shown, found, self.round, self.asked
        )

    # Searching

    def _known(self) -> dict[str, str]:
        """What Claude is told when it writes search phrases."""
        known = {a.question.text: a.text for a in self.answers.values() if a.text}
        if self.person:
            known["The person in it is:"] = self.person.name
        if self._hint:
            known["A video that was close, but not the one:"] = self._hint
        return known

    def _search(self, count: int, keep: int, extra: list[Video] = ()) -> None:
        self.status = "Searching YouTube"
        phrases, found = self.sources.search(self.clue, self._known(), count, self._phrases)
        if found.limit_reached:
            self.notes.append("Today's YouTube searches ran out, so I'm using the videos I have.")
        videos = {v.id: v for v in [*extra, *found.videos]}
        self._add(list(videos.values()), keep, found.places, phrases)
        self._phrases += phrases  # last, so a retry reuses the saved searches

    def _add(self, videos: list[Video], keep: int, places: dict[str, int], phrases: list[str]) -> None:
        """Shortlist, label and score videos that aren't in the game yet."""
        self.fetched |= {v.id for v in videos}
        new = [v for v in videos if v.id not in self.videos]
        self.status = f"Picking the closest of {len(new)} videos"
        details = [a.detail for a in self.answers.values() if a.detail]
        close = self.sources.shortlist([self.clue, *phrases, *details], new, keep, places)
        # Videos whose comments quote the line always get in.
        quoting = [v.id for v in new if v.id in self._comments][:KEEP_LATER]
        close |= dict.fromkeys(quoting, max(close.values(), default=0))
        chosen = [v for v in new if v.id in close]
        if not chosen:
            return
        self.status = f"Reading about {len(chosen)} videos"
        quotes = {v.id: self._comments.get(v.id, []) for v in chosen}
        comments = self.sources.comments(chosen)
        self._comments |= {i: [*quotes[i], *comments[i]] for i in quotes}
        self._labels |= self.sources.labels(chosen, self._comments)
        self.videos |= {v.id: v for v in chosen}

        top = max(close.values())
        weights = {i: math.exp((c - top) / SPREAD) for i, c in close.items()}
        if len(self.scores) == 1 and not self._rejected:
            self.scores = scoring.start_scores(weights)
            for update in self._all_updates(list(weights)):
                self.scores = scoring.update(self.scores, *update)
        else:
            self.scores = scoring.add_new_items(self.scores, weights, self._all_updates(list(weights)))
        self._boost_quotes(list(weights))

    # Finding the person

    def _find_people(self) -> None:
        self.status = "Thinking of people it could be"
        name = self.answers["name"].detail
        suggested, saved = self.sources.people(self.clue, name)
        self._people = PeopleRound(self.book, suggested, saved, name)
        self._do(self._continue_people)

    def _continue_people(self) -> None:
        upcoming = self._people.next()
        if isinstance(upcoming, Question) and self.asked < MAX_QUESTIONS:
            self._ask(upcoming, self._continue_people)
        elif isinstance(upcoming, list) and upcoming:
            self.status = "Finding their pictures"
            self.sources.add_pictures(upcoming)
            self.step, self.faces = "faces", upcoming
        else:
            self._give_up_on_person()

    def _give_up_on_person(self) -> None:
        """Move to the other branch and keep every answer."""
        self._people, self._skip_fixed = None, False
        self.notes.append("I couldn't work out who it is, so I'll look for the video itself.")
        self._do(self._search_first)

    def _search_person(self) -> None:
        self.status = f"Looking through {self.person.name}'s videos"
        words = self.answers["exact_words"].detail if "exact_words" in self.answers else ""
        videos = []
        if self.sources.find_channel(self.person):
            videos, quotes = self.sources.channel_videos(self.person, words)
            self._comments |= quotes
        else:
            self.notes.append(f"I couldn't find a channel for {self.person.name}, so I'm searching everywhere.")
        self._search(PERSON_SEARCHES, KEEP_FIRST, videos)
        self._do(self._continue)

    # Scoring

    def _choices(self) -> dict[str, list]:
        """The scored questions left, as tables for gain()."""
        branch = "knows_someone" if self.person else "knows_nobody"
        return {
            q.id: self._tables(q, list(self.scores))
            for q in self.book.branch(branch)
            if q.scores in ("video", "facts") and q.id not in self.answers
        }

    def _tables(self, question: Question, ids: list[str]) -> list:
        if question.scores == "facts":
            facts = {i: self._facts(question, self.videos[i]) for i in ids if i in self.videos}
            return [(facts, question.options)]
        return scoring.box_tables(question, self._item_labels(ids))

    def _item_labels(self, ids: list[str]) -> dict[str, Labels]:
        return {i: self._labels[i] for i in ids if i in self._labels}

    def _facts(self, question: Question, video: Video) -> dict[str, float]:
        """Chances from the upload date or length, which need no labels."""
        n = len(question.options)
        if question.id == "when_seen":
            age = (date.today() - date.fromisoformat(video.upload_date)).days
            return {o: 1 / n if age >= DAYS_AGO[o] else UNLIKELY for o in question.options}
        seen = self.answers.get("seen_as")
        if not seen or "Short or Reel" not in seen.picks:
            return dict.fromkeys(question.options, 1 / n)
        whole = 0.8 if video.length <= SHORT else 0.2
        return {o: whole if o == "The whole video" else 1 / n for o in question.options}

    def _updates(self, answer: Answer, ids: list[str]) -> list[tuple]:
        """The answer as (labels, option, n, trust), for these videos."""
        question = answer.question
        if question.scores == "facts":
            labels, options = self._tables(question, ids)[0]
            given = answer.picks if answer.chances is None else [answer.chances] if answer.chances else []
            return [(labels, option, len(options), answer.trust) for option in given]
        if question.scores != "video":
            return []
        updates = scoring.box_updates(question, self._item_labels(ids), answer.scored)
        return [(*update, answer.trust) for update in updates]

    def _all_updates(self, ids: list[str]) -> list[tuple]:
        return [u for a in self.answers.values() for u in self._updates(a, ids)]

    def _boost_quotes(self, ids: list[str]) -> None:
        """Raise videos whose comments quote the exact words, once each."""
        answer = self.answers.get("exact_words")
        if not answer or not answer.detail:
            return
        factors = {
            i: quote_factor(answer.detail, self._comments.get(i, []))
            for i in ids if i in self.scores and i not in self._quoted
        }
        factors = {i: f for i, f in factors.items() if f > 1}
        self._quoted |= set(factors)
        if factors:
            self.scores = scoring.boost(self.scores, factors)

    def _raise_similar(self, video_id: str) -> None:
        """Up to double, for the video most like the close one."""
        video = self.videos[video_id]
        self._hint = video.title
        shown = {s.video.id for s in self.shown}
        others = [self.videos[i] for i in self.scores if i in self.videos and i not in shown]
        near = self.sources.similar(video, others)
        if near:
            low, high = min(near.values()), max(near.values())
            factors = {i: 1 + (s - low) / ((high - low) or 1) for i, s in near.items()}
            self.scores = scoring.boost(self.scores, factors)

    def _trust_kind_less(self) -> None:
        """The user says these are the wrong kind of video, so doubt that answer."""
        answer = self.answers.get("going_on")
        if not answer or answer.trust < 1:
            return
        for labels, option, n, trust in self._updates(answer, list(self.scores)):
            self.scores = scoring.change_trust(self.scores, labels, option, n, trust, trust / 2)
        answer.trust /= 2

    # Results

    def _originals_first(self, best: list[tuple[str, float]]) -> list[tuple[str, float]]:
        """Where the five hold copies of one clip, put the oldest upload first."""
        best = list(best)
        for a in range(len(best)):
            rest = [self.videos[i] for i, _ in best[a + 1 :]]
            if not rest:
                break
            near = self.sources.similar(self.videos[best[a][0]], rest)
            copies = [a, *(b for b in range(a + 1, len(best)) if near.get(best[b][0], 0) >= SAME_CLIP)]
            oldest = min(copies, key=lambda b: self.videos[best[b][0]].upload_date)
            best[a], best[oldest] = best[oldest], best[a]
        return best

    def _reason(self, video_id: str) -> str:
        """The answers this video fits."""
        labels = self._labels.get(video_id, {})
        fits = [
            option
            for qid, answer in self.answers.items()
            for option, _ in labels.get(qid, [])
            if option in answer.picks
        ]
        if video_id in self._quoted:
            fits.insert(0, "a comment quotes the line")
        return "Fits: " + ", ".join(fits) if fits else "Close to your clue"
