"""Plays solved clues automatically and reports how often the right video is found.

uv run eval.py                 the practice clues in data/clues.json
uv run eval.py --final         the final clues; run these once, at the very end
uv run eval.py --file data/clues_sample.json --rounds 3

Each clue in the file:
  clue          what the person wrote
  set           "practice" or "final"
  video_ids     every correct video you know of, reposts included
  title_words   optional: a video whose title has all these words is also correct
  answers       {question id: option, list of options, or typed text}, only what they said
  person        optional: who is in it, if they knew them a little
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from finder import game as game_module
from finder.game import Game, plain
from finder.llm.base import LLMError
from finder.questions import QuestionsError
from finder.scoring import NOT_SURE, SETTINGS, top
from finder.setup import load
from finder.youtube import LimitError, Video, YouTubeError

ROOT = Path(__file__).resolve().parent


def is_right(clue: dict, video: Video) -> bool:
    if video.id in clue["video_ids"]:
        return True
    words = clue.get("title_words")
    return bool(words) and set(words) <= set(plain(video.title).split())


def check_clues(clues: list[dict], book) -> None:
    """Stops early on a mistake, rather than scoring it as a miss."""
    for clue in clues:
        name = clue.get("clue", "")[:40]
        if not clue.get("clue") or not clue.get("video_ids") or clue.get("set") not in ("practice", "final"):
            sys.exit(f"'{name}' needs a clue, video_ids and a set (practice or final).")
        for qid, answer in clue.get("answers", {}).items():
            question = book.questions.get(qid)
            if not question:
                sys.exit(f"'{name}': there is no question '{qid}'.")
            picks = answer if isinstance(answer, list) else [answer]
            if question.type != "typed" and not set(picks) <= set(question.options):
                sys.exit(f"'{name}': '{answer}' isn't an option of {qid}.")


def play(clue: dict, sources, book, rounds: int) -> dict:
    """One game. The right video is only used here, to press Yes or None."""
    game = Game(sources, book, clue["clue"], knows_someone=bool(clue.get("person")))
    game.start()
    result = {"clue": clue["clue"], "found_round": None, "claimed": None, "first_five": None}

    while game.step != "over":
        if game.videos and result["first_five"] is None:  # before any question about the video
            best = [game.videos[i] for i, _ in top(game.scores, 5)]
            result["first_five"] = any(is_right(clue, v) for v in best)
            result["fetched_first"] = bool(set(right_ids(clue, sources, game)))
        if game.step == "question":
            given = clue.get("answers", {}).get(game.question.id)
            if game.question.type == "typed":
                game.answer([], given or "")
            else:
                game.answer(given if isinstance(given, list) else [given or NOT_SURE])
        elif game.step == "faces":
            wanted = plain(clue["person"])
            face = next((f for f in game.faces if wanted in plain(f.name)), None)
            result["person_found"] = bool(face) or result.get("person_found", False)
            game.pick_face(face) if face else game.reject_faces()
        else:
            if result["claimed"] is None:
                result["claimed"] = round(sum(s.score for s in game.shown), 2)
            right = next((s.video for s in game.shown if is_right(clue, s.video)), None)
            if right:
                result["found_round"], result["video"] = game.round, right.title
                game.accept(right.id)
            elif game.round >= rounds:
                break
            else:
                game.reject()

    found = right_ids(clue, sources, game)
    result |= {
        "fetched": bool(found), "labelled": bool(set(found) & set(game.videos)),
        "questions": game.asked, "rounds": game.round,
        "answers": {qid: a.text or NOT_SURE for qid, a in game.answers.items()},
    }
    return result


def right_ids(clue: dict, sources, game: Game) -> list[str]:
    videos = sources.saved_videos(list(game.fetched))
    return [v.id for v in videos if is_right(clue, v)]


def plain_search(clue: dict, sources) -> dict:
    """What typing the clue into YouTube gives."""
    videos = sources.plain_search(clue["clue"])
    right = [place for place, v in enumerate(videos) if is_right(clue, v)]
    return {"fetched": bool(right), "top_five": bool(right) and right[0] < 5}


def table(results: list[dict]) -> str:
    n = len(results)

    def row(name, fetched, five, questions):
        return f"| {name} | {fetched} of {n} | {five} of {n} | {questions} |"

    average = sum(r["questions"] for r in results) / n
    return "\n".join([
        "| Version | Fetched | In top five | Average questions |",
        "|---|---|---|---|",
        row("Plain YouTube search", sum(r["plain"]["fetched"] for r in results),
            sum(r["plain"]["top_five"] for r in results), 0),
        row("Claude's searches only", sum(bool(r.get("fetched_first")) for r in results),
            sum(bool(r["first_five"]) for r in results), 0),
        row("Plus questions and scoring", sum(bool(r.get("fetched_first")) for r in results),
            sum(r["found_round"] == 1 for r in results), f"{average:.1f}"),
        row("Plus searching again", sum(r["fetched"] for r in results),
            sum(bool(r["found_round"]) for r in results), f"{average:.1f}"),
    ])


def why_missed(result: dict) -> str:
    if not result["fetched"]:
        return "never fetched, so the search phrases failed"
    if not result["labelled"]:
        return "fetched, but the shortlist dropped it"
    return "in the game, but ranked too low"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    options = argparse.ArgumentParser(description="Play solved clues automatically.")
    options.add_argument("--file", type=Path, default=ROOT / "data" / "clues.json")
    options.add_argument("--final", action="store_true", help="run the final clues, once")
    options.add_argument("--rounds", type=int, default=game_module.MAX_ROUNDS)
    args = options.parse_args()
    if not args.file.exists():
        sys.exit(f"{args.file} doesn't exist yet. See the top of eval.py for what goes in it.")

    wanted = "final" if args.final else "practice"
    everything = json.loads(args.file.read_text(encoding="utf-8"))
    clues = [c for c in everything if c.get("set") == wanted]
    if not clues:
        sys.exit(f"There are no {wanted} clues in {args.file.name}.")
    sources, book = load()
    check_clues(everything, book)

    results = []
    for number, clue in enumerate(clues, start=1):
        print(f"{number}/{len(clues)} {clue['clue'][:70]}", flush=True)
        try:
            result = {"plain": plain_search(clue, sources), **play(clue, sources, book, args.rounds)}
        except LimitError as e:
            print(f"Stopped: {e} Run the same command tomorrow; saved searches are free.")
            break
        if sources.searches_left() <= 0:
            print("Stopped: today's searches ran out during this clue, so it isn't counted.")
            break
        results.append(result)
        if result["found_round"]:
            print(f"   found in round {result['found_round']}: {' '.join(result['video'].split())}")
        else:
            print(f"   MISSED: {why_missed(result)}")
    if not results:
        return

    claims = [r for r in results if r["claimed"] is not None]
    claimed = sum(r["claimed"] for r in claims) / len(claims) if claims else 0
    right = sum(r["found_round"] == 1 for r in claims) / len(claims) if claims else 0
    print(f"\n{table(results)}\n")
    print(f"In round 1 the app claimed {claimed:.0%} on average and was right {right:.0%} of the time.")

    limits = ("MAX_QUESTIONS", "KEEP_FIRST", "KEEP_LATER", "FIRST_SEARCHES", "LATER_SEARCHES", "MAX_EARLY", "SPREAD")
    run = {
        "date": datetime.now().isoformat(timespec="seconds"), "file": args.file.name, "set": wanted,
        "clues_planned": len(clues), "rounds": args.rounds,
        "settings": SETTINGS | {name: getattr(game_module, name) for name in limits},
        "claimed": claimed, "right": right, "results": results,
    }
    folder = ROOT / "results"
    folder.mkdir(exist_ok=True)
    path = folder / f"{datetime.now():%Y-%m-%d_%H%M%S}_{wanted}.json"
    path.write_text(json.dumps(run, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved {path.relative_to(ROOT)}")


if __name__ == "__main__":
    try:
        main()
    except (LLMError, YouTubeError, QuestionsError) as e:
        sys.exit(str(e))
