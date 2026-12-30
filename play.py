"""Find a video in the terminal. Run: uv run play.py"""

import sys

from finder.game import Game
from finder.llm.base import LLMError
from finder.questions import QuestionsError
from finder.scoring import NOT_IN_LIST, NOT_SURE, top
from finder.setup import load
from finder.youtube import YouTubeError


def choose(prompt: str, allowed: set[str]) -> str:
    while True:
        typed = input(prompt).strip().lower()
        if typed in allowed:
            return typed
        print("Type one of:", ", ".join(sorted(allowed, key=lambda a: (len(a), a))))


def ask(game: Game) -> None:
    question = game.question
    print(f"\n{game.asked + 1}. {question.text}")
    if question.type == "typed":
        game.answer([], input("(Enter to skip) > "))
        return
    for number, option in enumerate(question.options, start=1):
        print(f"  {number}. {option}")
    print(f"  0. {NOT_SURE}")

    if question.type == "pick any":
        typed = input("Numbers with spaces between them, or your own words > ").strip()
        if typed and not typed.replace(" ", "").isdecimal():
            game.answer([], typed)
            return
        numbers = {int(t) for t in typed.split()}
        game.answer([o for n, o in enumerate(question.options, start=1) if n in numbers])
        return
    typed = ""
    while not typed or (typed.isdecimal() and int(typed) > len(question.options)):
        typed = input("A number, or your own words > ").strip()
    if not typed.isdecimal():
        game.answer([], typed)
        return
    number = int(typed)
    game.answer([question.options[number - 1] if number else NOT_SURE])


def show_scores(game: Game) -> None:
    for video_id, score in top(game.scores, 5):
        print(f"    {score:>5.1%}  {' '.join(game.videos[video_id].title.split())[:80]}")
    print(f"    {game.scores[NOT_IN_LIST]:>5.1%}  (not in list)")


def show_faces(game: Game) -> None:
    print("\nDo you see them here?")
    for number, person in enumerate(game.faces, start=1):
        print(f"  {number}. {person.name}")
    print("  0. None of them")
    number = int(choose("> ", {str(n) for n in range(len(game.faces) + 1)}))
    print("Looking...")
    game.pick_face(game.faces[number - 1]) if number else game.reject_faces()


def show_videos(game: Game) -> None:
    print(f"\nRound {game.round}. Is it one of these?")
    for number, item in enumerate(game.shown, start=1):
        video = item.video
        print(f"  {number}. {' '.join(video.title.split())}  [{video.channel}]")
        print(f"     https://youtu.be/{video.id}  {item.score:.0%}  {item.reason}")
    numbers = {str(n) for n in range(1, len(game.shown) + 1)}
    print("Type the number if it's right, c and the number if it's close (c2),")
    print("n for none of them, or w for none and the wrong kind of video.")
    typed = choose("> ", numbers | {f"c{n}" for n in numbers} | {"n", "w"})
    if typed in numbers:
        game.accept(game.shown[int(typed) - 1].video.id)
        return
    print("Looking for more...")
    close = game.shown[int(typed[1:]) - 1].video.id if typed[0] == "c" else None
    game.reject(close, wrong_kind=typed == "w")


def play_step(game: Game) -> None:
    for note in game.notes:
        print(f"\n{note}")
    if game.step == "new":
        game.start()
    elif game.step == "retry":
        game.retry()
    elif game.step == "question":
        scored = game.question.scores in ("video", "facts")
        ask(game)
        if scored:
            show_scores(game)
    elif game.step == "faces":
        show_faces(game)
    else:
        show_videos(game)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    clue = input("What happened, or what was said? ").strip()
    if not clue:
        sys.exit("Type a clue first.")
    knows = choose("Do you know anyone in it, even a little? (y/n) ", {"y", "n"}) == "y"
    print("Getting ready. This can take a minute or two...")
    sources, book = load()
    game = Game(sources, book, clue, knows)
    while game.step != "over":
        try:
            play_step(game)
        except (LLMError, YouTubeError) as e:
            print(f"\n{e}")
            input("Press Enter to try again, or Ctrl+C to stop. ")
    if game.found:
        print(f"\nFound it in round {game.round}, after {game.asked} questions.")
    else:
        print("\nSorry, I couldn't find it.")


if __name__ == "__main__":
    try:
        main()
    except (LLMError, YouTubeError, QuestionsError) as e:
        sys.exit(f"\n{e}")
    except (KeyboardInterrupt, EOFError):
        print("\nGame stopped.")
