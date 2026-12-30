"""Plays whole games with fake sources. No Claude, YouTube or model."""

import random

import pytest

from finder import game as game_module
from finder.fetch import Found
from finder.game import Game, quote_factor
from finder.llm.base import LLMError
from finder.people import PeopleRound, Person, by_alias, same_person
from finder.questions import load_questions
from finder.scoring import NOT_IN_LIST, NOT_SURE
from tests.test_labels import make_video

BOOK = load_questions()


class FakeSources:
    """Every search finds 30 new videos with random labels. "target" turns up in search target_at."""

    def __init__(self, target_at=1, seed=0):
        self.random = random.Random(seed)
        self.target_at = target_at
        self.searches, self.saved, self.quotes = [], [], {}
        self.fail = self.limit = False
        self.truth = {}
        self.read, self.reading, self.fail_reading = [], {}, False
        self.suggested, self.saved_people = [], []

    def search(self, clue, answers, count, used):
        if self.fail:
            raise RuntimeError("offline")
        self.searches.append((count, dict(answers), list(used)))
        turn = len(self.searches)
        videos = [make_video(f"s{turn}-{n}", date="2019-01-01") for n in range(30)]
        if turn == self.target_at:
            videos.append(make_video("target"))
        return [f"phrase {turn}-{n}" for n in range(count)], Found(videos, count, self.limit, {})

    def shortlist(self, queries, videos, keep, places):
        first = sorted(videos, key=lambda v: v.id != "target")
        return {v.id: 0.5 for v in first[:keep]}

    def similar(self, video, others):
        return {v.id: 0.1 for v in others}

    def comments(self, videos):
        return {v.id: self.quotes.get(v.id, []) for v in videos}

    def labels(self, videos, comments):
        made = {}
        for video in videos:
            made[video.id] = {
                q.id: [(self.random.choice(q.options), "high")]
                for q in BOOK.questions.values() if q.scores == "video"
            }
        if "target" in made:
            self.truth = made["target"]
        return made

    def people(self, clue, name):
        return self.suggested, self.saved_people

    def add_pictures(self, people):
        pass

    def find_channel(self, person):
        return True

    def channel_videos(self, person, words):
        return [make_video("target"), make_video("other")], {"target": [f"{words} 1:23"]}

    def read_answer(self, clue, question, typed):
        self.read.append((question.id, typed))
        if self.fail_reading:
            raise LLMError("Groq error: busy")
        return dict(self.reading)

    def save_game(self, *args):
        self.saved.append(args)


def play(game, sources, honest=True):
    """Answer truthfully and reject until the target is shown."""
    game.step == "new" and game.start()
    while game.step != "over":
        total = sum(game.scores.values())
        assert total == pytest.approx(1)
        if game.step == "question":
            fits = [o for o, _ in sources.truth.get(game.question.id, [])] if honest else []
            game.answer(fits or [NOT_SURE])
        else:
            ids = [s.video.id for s in game.shown]
            game.accept("target") if "target" in ids else game.reject()


def test_finds_the_video():
    sources = FakeSources()
    game = Game(sources, BOOK, "a clue")
    play(game, sources)
    assert game.found == "target" and game.round == 1
    assert [q for q in game.answers][:3] == ["going_on", "language", "main_person"]
    assert 3 <= game.asked <= 7
    clue, branch, _, shown, found, rounds, asked = sources.saved[0]
    assert (clue, branch, found, rounds, asked) == ("a clue", "knows_nobody", "target", 1, game.asked)
    assert "target" in shown


def test_finds_a_video_that_only_turns_up_later():
    sources = FakeSources(target_at=2)
    game = Game(sources, BOOK, "a clue")
    play(game, sources)
    assert game.found == "target" and game.round <= 3


@pytest.mark.parametrize("seed", range(5))
def test_limits_of_a_lost_game(seed):
    sources = FakeSources(target_at=0, seed=seed)
    game = Game(sources, BOOK, "a clue")
    play(game, sources, honest=False)
    shown = sources.saved[0][3]
    assert game.found is None and game.round == 5
    assert game.asked <= 20
    assert len(shown) == len(set(shown))  # rejected videos never come back
    assert sum(count for count, _, _ in sources.searches) <= 14
    # A new search follows every None but the last.
    assert sum(count == 2 for count, _, _ in sources.searches) == 4


def test_later_searches_know_the_answers_and_old_phrases():
    sources = FakeSources(target_at=0)
    game = Game(sources, BOOK, "a clue")
    game.start()
    while game.step == "question":
        game.answer(["Prank"] if game.question.id == "going_on" else [NOT_SURE])
    game.reject()
    assert game.question.id == "exact_words"  # one Search words question first
    game.answer([], "to be fair")
    count, answers, used = sources.searches[-1]
    assert count == 2 and len(used) >= 4
    assert answers["What was going on?"] == "Prank"
    assert answers["Any exact words you remember?"] == "to be fair"
    assert NOT_SURE not in answers.values()


def shown_game(sources):
    game = Game(sources, BOOK, "a clue")
    game.start()
    while game.step == "question":
        game.answer([game.question.options[0]])
    return game


def test_close_raises_similar_videos():
    sources = FakeSources(target_at=0)
    game = shown_game(sources)
    ids = [i for i in game.scores if i not in {s.video.id for s in game.shown} | {NOT_IN_LIST}]
    a, b = ids[:2]
    sources.similar = lambda video, others: {v.id: float(v.id == a) for v in others}
    before = game.scores[a] / game.scores[b]
    game.reject(close_to=game.shown[0].video.id)
    assert game.scores[a] / game.scores[b] == pytest.approx(2 * before)


def test_wrong_kind_halves_the_trust_once():
    game = shown_game(FakeSources(target_at=0))
    game.reject(wrong_kind=True)
    assert game.answers["going_on"].trust == 0.5
    game._trust_kind_less()
    assert game.answers["going_on"].trust == 0.5


def test_failure_can_be_retried():
    sources = FakeSources()
    sources.fail = True
    game = Game(sources, BOOK, "a clue")
    with pytest.raises(RuntimeError):
        game.start()
    assert game.step == "retry"
    sources.fail = False
    game.retry()
    assert game.step == "question"

    while game.step == "question":
        game.answer([NOT_SURE])
    game.reject()
    asked, rounds = game.asked, game.round
    sources.fail = True
    with pytest.raises(RuntimeError):
        game.answer([], "words")
    sources.fail = False
    game.retry()
    assert game.asked == asked + 1 and game.round == rounds and game.step == "question"


def test_nothing_found_ends_politely():
    sources = FakeSources()
    sources.search = lambda *args: (["p"], Found([], 1, True, {}))
    game = Game(sources, BOOK, "a clue")
    play(game, sources)
    assert game.found is None


def test_oldest_copy_comes_first():
    game = shown_game(FakeSources(target_at=0))
    game.videos |= {"new": make_video("new", date="2024-01-01"), "old": make_video("old", date="2010-01-01")}
    game.videos |= {"x": make_video("x")}
    game.sources.similar = lambda v, others: {o.id: float({v.id, o.id} == {"new", "old"}) for o in others}
    order = game._originals_first([("new", 0.5), ("x", 0.3), ("old", 0.1)])
    assert [i for i, _ in order] == ["old", "x", "new"]


@pytest.mark.parametrize("comments, factor", [
    (["He said TO BE FAIR, though!"], 3), (["1:23 to be fair though"], 5),
    (["to be fairly honest"], 1), ([], 1),
])
def test_quotes(comments, factor):
    assert quote_factor("to be fair", comments) == factor


def test_one_word_is_not_a_quote():
    assert quote_factor("the", ["the 1:23"]) == 1


def test_facts_use_the_upload_date_and_length():
    game = shown_game(FakeSources(target_at=0))
    seen, whole = BOOK.questions["when_seen"], BOOK.questions["whole"]
    new = make_video("n", date=game_module.date.today().isoformat())
    old = make_video("o", date="2010-01-01", length=1000)
    assert game._facts(seen, new)["1-3 years ago"] < game._facts(seen, old)["1-3 years ago"]
    game.answers.pop("seen_as", None)
    assert game._facts(whole, new) == game._facts(whole, old)
    game.answers["seen_as"] = game_module.Answer(BOOK.questions["seen_as"], ["Short or Reel"])
    assert game._facts(whole, new)["The whole video"] > game._facts(whole, old)["The whole video"]


# Typed answers


def test_typed_answer_moves_the_scores_and_is_saved():
    sources = FakeSources(target_at=0)
    sources.reading = {"Prank": 0.7, "Sport": 0.2}
    game = Game(sources, BOOK, "a clue")
    game.start()
    before = dict(game.scores)
    kinds = dict(zip(before, ("Prank", "Sport", "Gaming")))
    for video_id, kind in kinds.items():
        game._labels[video_id]["going_on"] = [(kind, "high")]
    game.answer([], "he got tricked")
    change = {kind: game.scores[i] / before[i] for i, kind in kinds.items()}
    assert change["Prank"] > change["Sport"] > change["Gaming"] > 0
    assert "Prank (70%), Sport (20%)" in game.notes[0]
    assert game.answers["going_on"].text == "he got tricked" and game.answers["going_on"].picks == ["Prank"]
    game.answer(["English"], "with an accent")  # a tapped option needs no reading
    assert sources.read == [("going_on", "he got tricked")]
    sources.reading = {}
    play(game, sources, honest=False)
    assert sources.saved[0][2]["going_on"] == {"typed": "he got tricked", "read_as": {"Prank": 0.7, "Sport": 0.2}}


@pytest.mark.parametrize("failing", [True, False])
def test_unreadable_answer_changes_no_scores_but_is_kept(failing):
    sources = FakeSources(target_at=0)
    sources.fail_reading = failing
    game = Game(sources, BOOK, "a clue")
    game.start()
    before = dict(game.scores)
    game.answer(["Something else"], "hmm")
    assert game.scores == pytest.approx(before) and game.step == "question" and game.asked == 1
    assert game.notes and game._known()["What was going on?"] == "hmm"


def test_typed_answers_for_boxes_dates_and_people():
    sources = FakeSources(target_at=0)
    game = shown_game(sources)
    ids = list(game.scores)
    looks = game_module.Answer(BOOK.questions["looks"], ["Glasses"], "long hair I think")
    sources.reading = {"Long hair": 0.8}
    game._read(looks)
    assert looks.chances == {"Long hair": 0.8, "Glasses": 1.0}
    assert [u[1:3] for u in game._updates(looks, ids)] == [({"yes": 0.8}, 2), ({"yes": 1.0}, 2)]
    seen = game_module.Answer(BOOK.questions["when_seen"], [], "last year", chances={"1-3 years ago": 0.9})
    assert game._updates(seen, ids)[0][1] == {"1-3 years ago": 0.9}

    found = PeopleRound(BOOK, [], make_people(10))
    option = BOOK.questions["p_makes"].options[0]
    found.answer(BOOK.questions["p_makes"], {option: 0.9})
    assert found.scores["person0"] > found.scores["person1"]


# Knows someone


def make_people(count):
    options = BOOK.questions["p_makes"].options
    return [Person(f"Person {n}", labels={"p_makes": [(options[n % len(options)], "high")]}) for n in range(count)]


def person_game(suggested=3):
    sources = FakeSources(target_at=0)
    people = make_people(40)
    sources.saved_people, sources.suggested = people, people[:suggested]
    game = Game(sources, BOOK, "a clue", knows_someone=True)
    game.start()
    return game, sources


def answer_until(game, step):
    while game.step == "question" and game.step != step:
        game.answer([NOT_SURE])


def test_person_then_video():
    game, sources = person_game()
    assert game.question.id == "name"
    answer_until(game, "faces")
    assert game.step == "faces" and len(game.faces) == 6 and game.asked <= 5
    assert {"Person 0", "Person 1", "Person 2"} <= {p.name for p in game.faces}

    game.pick_face(game.faces[0])
    assert game.question.id == "exact_words"
    game.answer([], "to be fair")
    count, answers, _ = sources.searches[0]
    assert count == 2 and answers["The person in it is:"] == game.person.name
    assert "target" in game._quoted
    answer_until(game, "videos")
    assert "target" in [s.video.id for s in game.shown]


def test_two_rejected_face_sets_switch_branch_and_keep_answers():
    game, sources = person_game()
    answer_until(game, "faces")
    first = {p.name for p in game.faces}
    game.reject_faces()
    answer_until(game, "faces")
    assert not first & {p.name for p in game.faces}
    answers = len(game.answers)
    game.reject_faces()
    assert game.question.id == "going_on" and game.notes
    assert len(game.answers) == answers and sources.searches[0][0] == 4
    play(game, sources, honest=False)
    assert game.asked <= 20


def test_one_person_under_two_names():
    index = by_alias([Person("Bhuvan Bam (BB Ki Vines)", "bbkivines"), Person("MKBHD (Marques Brownlee)")])
    assert same_person(Person("BB Ki Vines (Bhuvan Bam)"), index).name == "Bhuvan Bam (BB Ki Vines)"
    assert same_person(Person("Marques Brownlee"), index).name == "MKBHD (Marques Brownlee)"
    assert same_person(Person("Someone Else"), index) is None


def test_first_guess_counts_most():
    found = PeopleRound(BOOK, [Person("First"), Person("Second")], [*make_people(20)])
    assert found.scores["first"] > found.scores["second"] > found.scores["person0"]


def test_part_of_a_name_helps():
    people = [Person("Markiplier"), *make_people(20)]
    found = PeopleRound(BOOK, [], people, name="mark")
    assert max(found.scores, key=lambda k: found.scores[k] if k != NOT_IN_LIST else 0) == "markiplier"
