"""The maths behind the guessing. Knows nothing about YouTube or Claude.

scores: {item: chance it is the right one}. Always adds up to 1.
labels: {item: (option, sureness)} for one question. A missing item is unknown.
A label can also be {option: chance}, for facts the code works out itself.
An answer is one option, or {option: chance} when it was typed and could mean several.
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
    if isinstance(option, dict):  # what's missing from 1 is "can't tell", which favours nobody
        known = sum(share * chance(label, o, n, trust) for o, share in option.items())
        return known + (1 - sum(option.values())) / n
    if isinstance(label, dict):
        return label[option]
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
    expected = total = 0
    for option in options:
        likelihood = sum(
            score * chance(labels.get(item, UNKNOWN), option, n)
            for item, score in scores.items()
        )
        expected += likelihood * uncertainty(update(scores, labels, option, n))
        total += likelihood  # 1, unless the label is a table of chances
    return uncertainty(scores) - expected / total


def best_question(scores, questions):
    """The most useful question, as (id, gain). The earlier one wins a tie.

    questions: {id: (labels, options)}, holding only those not asked yet.
    """
    if not questions:
        return None, 0.0
    gains = {qid: gain(scores, *question) for qid, question in questions.items()}
    best = max(gains, key=gains.get)
    return best, gains[best]


def boost(scores, factors):
    """Multiply some items' scores, then rescale."""
    return rescale({item: s * factors.get(item, 1) for item, s in scores.items()})


def change_trust(scores, labels, option, n, old, new):
    """Redo one earlier update as if the answer had been trusted differently."""
    return boost(scores, {
        item: chance(labels.get(item, UNKNOWN), option, n, new)
        / chance(labels.get(item, UNKNOWN), option, n, old)
        for item in scores
    })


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


# Questions from questions.json, where an item can have several labels.
# item_labels: {item: {question id: [(option, sureness), ...]}}

# Someone who makes "a mix" may be remembered for any part of it, so these labels are weak evidence.
CATCH_ALL = {
    "A mix", "More than one", "More than one of these", "It varies", "It changed",
    "Several places", "Mixed ages", "The whole time", "Both", "A bit of both",
}


def box_tables(question, item_labels):
    """The question as a list of (labels, options), ready for gain().

    "Pick any" gives one yes/no table for each box. Others give one table.
    """
    found = {item: labels.get(question.id, []) for item, labels in item_labels.items()}
    if question.type != "pick any":
        labels = {item: some[0] for item, some in found.items() if some}
        weak = {item: (option, "low") for item, (option, _) in labels.items() if option in CATCH_ALL}
        return [(labels | weak, question.options)]
    return [
        ({item: ("yes", dict(some)[box]) for item, some in found.items() if box in dict(some)}, ["yes", "no"])
        for box in question.options
    ]


def best_box_question(scores, choices):
    """Like best_question, for {id: box_tables(...)}. A question counts as its best box."""
    best, best_gain = None, 0.0
    for qid, tables in choices.items():
        value = max(gain(scores, labels, options) for labels, options in tables)
        if value > best_gain + 1e-9:
            best, best_gain = qid, value
    return best, best_gain


def box_updates(question, item_labels, picks):
    """The updates for an answer, as (labels, option, n). Empty boxes are ignored.

    picks: the chosen options, or {option: chance} for a typed answer.
    """
    tables = box_tables(question, item_labels)
    if isinstance(picks, dict):
        if question.type != "pick any":
            return [(tables[0][0], picks, len(question.options))] if picks else []
        return [(tables[question.options.index(o)][0], {"yes": share}, 2) for o, share in picks.items()]
    picks = [pick for pick in picks if pick in question.options]
    if question.type != "pick any":
        return [(tables[0][0], pick, len(question.options)) for pick in picks[:1]]
    return [(tables[question.options.index(pick)][0], "yes", 2) for pick in picks]
