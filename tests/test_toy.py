"""Plays the toy game automatically, with one wrong answer in every game."""

from finder.scoring import SETTINGS, top
from play_toy import load, play

PEOPLE, QUESTIONS = load()


def play_as(name, wrong_at=None, wrong_pick=0):
    """Answer from the person's own labels, except for question number wrong_at."""
    count = 0

    def ask(qid, question):
        nonlocal count
        count += 1
        truth = PEOPLE[name][qid][0]
        if count - 1 != wrong_at:
            return truth
        wrong = [option for option in question["options"] if option != truth]
        return wrong[wrong_pick % len(wrong)]

    scores, asked = play(PEOPLE, QUESTIONS, ask)
    return top(scores, 1)[0][0], asked


def accuracy_with_one_wrong_answer():
    """Share of right first guesses for each person, over every wrong answer."""
    results = {}
    for name in PEOPLE:
        wins = []
        for wrong_at in range(SETTINGS["max_questions"]):
            for wrong_pick in range(9):  # the longest question has 9 wrong options
                guess, asked = play_as(name, wrong_at, wrong_pick)
                if wrong_at < len(asked):  # else it ended before the wrong answer
                    wins.append(guess == name)
        results[name] = sum(wins) / len(wins)
    return results


def test_every_label_is_a_real_option():
    for person in PEOPLE.values():
        assert set(person) == set(QUESTIONS)
        for qid, (option, sureness) in person.items():
            assert option in QUESTIONS[qid]["options"]
            assert sureness in SETTINGS["sureness"]


def test_right_answers_find_everyone():
    for name in PEOPLE:
        guess, asked = play_as(name)
        assert guess == name
        assert 3 <= len(asked) <= 7
        assert len(set(asked)) == len(asked)


def test_right_in_6_of_10_games_with_one_wrong_answer():
    results = accuracy_with_one_wrong_answer()
    assert sum(results.values()) / len(results) >= 0.6
