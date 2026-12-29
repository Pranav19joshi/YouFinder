"""The maths behind the guessing. Knows nothing about YouTube or Claude.

scores: {item: chance it is the right one}. Always adds up to 1.
labels: {item: (option, sureness)} for one question. A missing item is unknown.
"""

import math

NOT_IN_LIST = "not in list"
NOT_SURE = "Not sure"
UNKNOWN = (None, "unknown")

SETTINGS = {
    "sureness": {"high": 0.8, "medium": 0.5, "low": 0.25, "unknown": 0.0},
    "not_in_list_start": 0.2,  # share kept for "we haven't found it yet"
    "new_items_share": 0.7,  # how much of "not in list" new items take
    "min_questions": 3,
    "max_questions": 7,
    "search_again": 0.4,  # search early when "not in list" reaches this
    "show_count": 5,  # how many results are shown together
    "show_at": 0.8,  # show them when their scores add up to this
    "min_gain": 0.1,  # below this, another question isn't worth asking
}


def rescale(scores):
    """Make the scores add up to 1 again."""
    total = sum(scores.values())
    return {item: score / total for item, score in scores.items()}


def start_scores(weights):
    """First scores. A bigger weight means a better match to the clue."""
    kept = SETTINGS["not_in_list_start"]
    scores = {item: s * (1 - kept) for item, s in rescale(weights).items()}
    scores[NOT_IN_LIST] = kept
    return scores


def chance(label, option, n, trust=1.0):
    """How likely someone thinking of this item is to pick this option.

    The label's weight goes to its own option. The rest is shared equally by
    all n options, so a wrong answer lowers an item but never removes it.
    """
    labelled_option, sureness = label
    weight = SETTINGS["sureness"][sureness] * trust
    return (1 - weight) / n + (weight if option == labelled_option else 0)


def update(scores, labels, option, n, trust=1.0):
    """Scores after the user picks an option from a question with n options."""
    if option == NOT_SURE:
        return scores
    return rescale({
        item: score * chance(labels.get(item, UNKNOWN), option, n, trust)
        for item, score in scores.items()
    })


def uncertainty(scores):
    """Entropy in bits: 0 when certain, higher when the scores are spread out."""
    return -sum(s * math.log2(s) for s in scores.values() if s > 0)


def gain(scores, labels, options):
    """How much uncertainty a question should remove, averaged over its answers."""
    n = len(options)
    expected = 0
    for option in options:
        likelihood = sum(
            score * chance(labels.get(item, UNKNOWN), option, n)
            for item, score in scores.items()
        )
        expected += likelihood * uncertainty(update(scores, labels, option, n))
    return uncertainty(scores) - expected


def best_question(scores, questions):
    """The most useful question, as (id, gain). The earlier one wins a tie.

    questions: {id: (labels, options)}, holding only those not asked yet.
    """
    if not questions:
        return None, 0.0
    gains = {qid: gain(scores, *question) for qid, question in questions.items()}
    best = max(gains, key=gains.get)
    return best, gains[best]


def remove_rejected(scores, rejected):
    """Drop items the user said no to, and rescale the rest."""
    return rescale({i: s for i, s in scores.items() if i not in rejected})


def add_new_items(scores, weights, answers):
    """Add newly found items, which take most of the "not in list" share.

    They split it by how well they match the clue (weights) and every earlier
    answer. answers: a list of (labels, option, n, trust).
    Don't pass rejected items: this function can't recognise them.
    """
    fits = {item: w for item, w in weights.items() if item not in scores}
    if not fits:
        return scores
    for labels, option, n, trust in answers:
        fits = update(fits, labels, option, n, trust)

    share = scores[NOT_IN_LIST] * SETTINGS["new_items_share"]
    added = {item: fit * share for item, fit in rescale(fits).items()}
    return {**scores, NOT_IN_LIST: scores[NOT_IN_LIST] - share, **added}


def top(scores, count):
    """The best items as (item, score), without "not in list"."""
    items = [pair for pair in scores.items() if pair[0] != NOT_IN_LIST]
    return sorted(items, key=lambda pair: pair[1], reverse=True)[:count]


def next_step(scores, asked, best_gain, searched_this_round, settings=SETTINGS):
    """What to do now: "ask", "search again" or "show"."""
    if asked < settings["min_questions"]:
        return "ask"
    if scores[NOT_IN_LIST] >= settings["search_again"] and not searched_this_round:
        return "search again"
    shown = sum(score for _, score in top(scores, settings["show_count"]))
    if (
        shown >= settings["show_at"]
        or asked >= settings["max_questions"]
        or best_gain < settings["min_gain"]
    ):
        return "show"
    return "ask"
