"""Think of one of 10 YouTubers and answer questions. Run: uv run play_toy.py"""

import json
from pathlib import Path

from finder import scoring

DATA = Path(__file__).parent / "data"

# The first three are always asked, in this order.
QUESTION_IDS = [
    "p_makes", "p_from", "p_language", "p_company", "p_who",
    "p_peak", "p_platform", "p_age", "p_style", "p_size",
]

# This game names one person, so it waits for one clear favourite.
TOY_SETTINGS = {**scoring.SETTINGS, "show_count": 1}


def load():
    """Return the people and the questions this game uses."""
    people = json.loads((DATA / "toy_people.json").read_text(encoding="utf-8"))
    every = json.loads((DATA / "questions.json").read_text(encoding="utf-8"))
    return people, {qid: every["questions"][qid] for qid in QUESTION_IDS}


def play(people, questions, ask):
    """Play one game. ask(id, question) returns the chosen option.

    Returns the final scores and the ids of the questions asked.
    """
    scores = scoring.start_scores({name: 1 for name in people})
    left = {}
    for qid, question in questions.items():
        labels = {n: tuple(p[qid]) for n, p in people.items() if qid in p}
        left[qid] = (labels, question["options"])

    asked = []
    while True:
        best, best_gain = scoring.best_question(scores, left)
        # There is nothing to search here, so say it has been done already.
        step = scoring.next_step(scores, len(asked), best_gain, True, TOY_SETTINGS)
        if step == "show":
            return scores, asked

        qid = best
        if len(asked) < TOY_SETTINGS["min_questions"]:
            qid = QUESTION_IDS[len(asked)]
        labels, options = left.pop(qid)
        option = ask(qid, questions[qid])
        scores = scoring.update(scores, labels, option, len(options))
        asked.append(qid)


def ask_in_terminal(qid, question):
    print(f"\n{question['text']}")
    for number, option in enumerate(question["options"], start=1):
        print(f"  {number}. {option}")
    print(f"  0. {scoring.NOT_SURE}")

    while True:
        typed = input("> ").strip()
        if typed == "0":
            return scoring.NOT_SURE
        if typed in map(str, range(1, len(question["options"]) + 1)):
            return question["options"][int(typed) - 1]
        print(f"Type a number from 0 to {len(question['options'])}.")


def main():
    people, questions = load()
    print("Think of one of these YouTubers:")
    print(", ".join(people))

    scores, asked = play(people, questions, ask_in_terminal)
    name, score = scoring.top(scores, 1)[0]
    print(f"\nMy guess after {len(asked)} questions: {name} ({score:.0%})\n")
    for item, value in sorted(scores.items(), key=lambda pair: -pair[1]):
        print(f"  {item:<18}{value:>6.1%}  {'#' * round(value * 40)}")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nGame stopped.")
