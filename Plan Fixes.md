# Plan fixes

Read this with `Video Finder Build Plan.pdf`. Where they differ, this file wins.

## 1. Question types (Part 2)

`knows` in `questions.json` now has `"type": "pick one"`. The start-up check stays as planned.
The ids of the main questions are their keys under `questions`, so the loader takes the id from the key.

## 2. "Pick any" labels (Parts 4 and 6)

This applies to `looks` and `p_looks`. Claude returns a list of pairs, one for each thing it can tell:

```json
{"id": "abc123", "labels": {
    "going_on": ["Accident or fail", "high"],
    "looks": [["Glasses", "high"], ["Long hair", "low"]]}}
```

- **Storage:** one row per option. The columns don't change. The unique key for `video_labels` is
  video id + question id + option, and for `people_labels` it is channel id + question id + option.
  "Pick one" questions must still have only one row per video or person.
- **Scoring:** each ticked box is one update with two options, yes and no. A listed option has the
  label `("yes", sureness)`. An option that isn't listed is unknown, not "no".
- **Empty boxes:** ignored, as the PDF says.
- **Choosing the question:** its gain is the highest yes/no gain of any single box.
- **Counting:** the whole question counts as one question, however many boxes are ticked.

For a ticked "Glasses" box, a video labelled Glasses, high gets 0.90 and an unlabelled one gets 0.50.

## 3. Search budget (Parts 3 and 4)

One search means one phrase sent to YouTube's search. Saved phrases cost nothing.

| When | Searches | Most in a game |
|---|---|---|
| Start | 4 | 4 |
| After None in rounds 1 to 4 | 2 each | 8 |
| "Not in list" reaches 40% | 1, once per round | 2 |
| **Total** | | **14** |

- None in round 5 ends the game, so it doesn't search.
- An early search never replaces the two searches after None.
- After two early searches, `game.py` passes `searched_this_round=True` to `next_step()`, so
  `scoring.py` needs no change.
- With the daily stop at 90, that is at least 6 full games a day, replacing the PDF's "about 8".
- If the daily stop is reached during a game, say so and carry on with the videos already found.
- A first run of the 15 practice clues can need up to 225 searches (15 x 14, plus 15 plain
  searches), so allow up to three days. Repeats use saved searches while the phrases stay the same.
