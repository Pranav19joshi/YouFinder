import pytest

from finder.scoring import (
    NOT_IN_LIST, NOT_SURE, SETTINGS, UNKNOWN, add_new_items, best_question,
    chance, gain, next_step, remove_rejected, start_scores, update,
)

# The worked example from section 4 of the plan.
OPTIONS = ["Accident or fail", "Prank", "Interview", "Sport", "Gaming", "Something else"]
SCORES = {"Boat fail": 0.35, "Street prank": 0.30, "Podcast clip": 0.15, NOT_IN_LIST: 0.20}
LABELS = {
    "Boat fail": ("Accident or fail", "high"),
    "Street prank": ("Prank", "high"),
    "Podcast clip": ("Interview", "medium"),
}


def total(scores):
    return pytest.approx(sum(scores.values()))


@pytest.mark.parametrize("sureness, n, match, other", [
    ("high", 2, 0.90, 0.10), ("high", 6, 0.83, 0.03),
    ("medium", 2, 0.75, 0.25), ("medium", 6, 0.58, 0.08),
    ("low", 2, 0.625, 0.375), ("low", 6, 0.375, 0.125),
    ("unknown", 2, 0.50, 0.50), ("unknown", 6, 0.17, 0.17),
])
def test_chance_matches_the_plan(sureness, n, match, other):
    label = ("yes", sureness) if sureness != "unknown" else UNKNOWN
    assert chance(label, "yes", n) == pytest.approx(match, abs=0.005)
    assert chance(label, "no", n) == pytest.approx(other, abs=0.005)


def test_half_trust_lowers_a_high_match():
    assert chance(("yes", "high"), "yes", 2, trust=0.5) == pytest.approx(0.70)


def test_worked_example():
    after = update(SCORES, LABELS, "Accident or fail", 6)
    assert {item: round(s * 100) for item, s in after.items()} == {
        "Boat fail": 84, "Street prank": 3, "Podcast clip": 4, NOT_IN_LIST: 10,
    }


def test_something_else_raises_not_in_list():
    after = update(SCORES, LABELS, "Something else", 6)
    assert after[NOT_IN_LIST] == pytest.approx(0.49, abs=0.005)


def test_scores_add_up_to_1_and_never_reach_0():
    scores = SCORES
    for option in OPTIONS * 3:
        scores = update(scores, LABELS, option, 6)
        assert total(scores) == 1
        assert min(scores.values()) > 0


def test_not_sure_changes_nothing():
    assert update(SCORES, LABELS, NOT_SURE, 6) == SCORES


def test_not_in_list_has_equal_chances():
    assert {chance(UNKNOWN, option, 6) for option in OPTIONS} == {1 / 6}


def test_start_scores_follow_the_weights():
    scores = start_scores({"a": 3, "b": 1})
    assert scores == pytest.approx({"a": 0.6, "b": 0.2, NOT_IN_LIST: 0.2})


def test_gain_prefers_a_question_that_separates_items():
    scores = start_scores({"a": 1, "b": 1})
    same = {"a": ("yes", "high"), "b": ("yes", "high")}
    split = {"a": ("yes", "high"), "b": ("no", "high")}
    options = ["yes", "no"]
    assert gain(scores, {}, options) == pytest.approx(0)
    assert gain(scores, split, options) > gain(scores, same, options)
    questions = {"same": (same, options), "split": (split, options)}
    assert best_question(scores, questions)[0] == "split"


def test_best_question_uses_order_for_ties_and_handles_none_left():
    scores = start_scores({"a": 1, "b": 1})
    labels = {"a": ("yes", "high")}
    questions = {"first": (labels, ["yes", "no"]), "second": (labels, ["yes", "no"])}
    assert best_question(scores, questions)[0] == "first"
    assert best_question(scores, {}) == (None, 0.0)


def test_remove_rejected():
    after = remove_rejected(SCORES, {"Boat fail"})
    assert "Boat fail" not in after
    assert total(after) == 1
    assert after["Street prank"] / after["Podcast clip"] == pytest.approx(2)


def test_new_items_share_70_percent_and_use_earlier_answers():
    labels = {"fits": ("Prank", "high"), "doesn't": ("Sport", "high")}
    after = add_new_items(SCORES, {"fits": 1, "doesn't": 1}, [(labels, "Prank", 6, 1.0)])
    assert total(after) == 1
    assert after["fits"] + after["doesn't"] == pytest.approx(0.14)
    assert after[NOT_IN_LIST] == pytest.approx(0.06)
    assert after["fits"] / after["doesn't"] == pytest.approx(25)
    assert after["Boat fail"] == SCORES["Boat fail"]


def test_adding_nothing_new_changes_nothing():
    assert add_new_items(SCORES, {"Boat fail": 1}, []) == SCORES


@pytest.mark.parametrize("scores, asked, best_gain, searched, expected", [
    ({"a": 0.9, NOT_IN_LIST: 0.1}, 2, 1.0, False, "ask"),  # too few questions
    ({"a": 0.6, NOT_IN_LIST: 0.4}, 3, 1.0, False, "search again"),
    ({"a": 0.6, NOT_IN_LIST: 0.4}, 3, 1.0, True, "ask"),  # searched already
    ({"a": 0.8, NOT_IN_LIST: 0.2}, 3, 1.0, False, "show"),  # sure enough
    ({"a": 0.7, NOT_IN_LIST: 0.3}, 7, 1.0, False, "show"),  # out of questions
    ({"a": 0.7, NOT_IN_LIST: 0.3}, 3, 0.05, False, "show"),  # nothing useful left
])
def test_next_step(scores, asked, best_gain, searched, expected):
    assert next_step(scores, asked, best_gain, searched) == expected


def test_next_step_counts_only_the_results_shown():
    scores = {"a": 0.5, "b": 0.4, NOT_IN_LIST: 0.1}
    assert next_step(scores, 3, 1.0, False) == "show"
    one = {**SETTINGS, "show_count": 1}
    assert next_step(scores, 3, 1.0, False, one) == "ask"


def test_typed_answer_between_two_options():
    labels = {"a": ("Nature", "high"), "b": ("Street", "high"), "c": ("Studio", "high")}
    scores = {"a": 0.25, "b": 0.25, "c": 0.25, NOT_IN_LIST: 0.25}
    sure = update(scores, labels, "Nature", 5)
    assert update(scores, labels, {"Nature": 1.0}, 5) == pytest.approx(sure)
    split = update(scores, labels, {"Nature": 0.6, "Street": 0.4}, 5)
    assert split["a"] > split["b"] > split["c"] > 0
    assert split["a"] < sure["a"]  # a mixed answer is weaker evidence
    assert update(scores, labels, {}, 5) == pytest.approx(scores)  # "can't tell" changes nothing
