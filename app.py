"""The web server. All the game logic is in finder/game.py, and the page is in web/. Run: uv run app.py"""

import os
import secrets
import sys
import threading
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, abort, jsonify, request

from finder import setup
from finder.game import Game
from finder.llm.base import LLMError
from finder.llm.providers import main_name, reader_names
from finder.questions import QuestionsError
from finder.scoring import NOT_SURE
from finder.shortlist import Shortlist
from finder.youtube import Video, YouTubeError

WEB = Path(__file__).resolve().parent / "web"
PROBLEMS = (LLMError, YouTubeError, QuestionsError)
MAX_GAMES = 50  # kept in memory; the oldest goes first
LONGEST_CLUE, LONGEST_ANSWER = 500, 200  # characters
READERS = {"groq": "Groq", "gemini": "Gemini", "claude": "Claude"}
# The page may only load its own code, YouTube's pictures and YouTube's player.
RULES = (
    "default-src 'self'; img-src 'self' data: https://i.ytimg.com https://*.ggpht.com https://*.googleusercontent.com;"
    " frame-src https://www.youtube.com; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)

load_dotenv()
server = Flask(__name__, static_folder=str(WEB), static_url_path="/web")
server.config["MAX_CONTENT_LENGTH"] = 20_000


@dataclass
class Play:
    """One game, with what the page needs to know about it."""

    clue: str
    knows_someone: bool
    reader: str
    game: Game | None = None
    turn: int = 0  # goes up with every action, so a second click on an old button is ignored
    busy: bool = True
    problem: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock)


games: dict[str, Play] = {}
model: list[Shortlist] = []  # shared by everyone, because it's slow to load
model_lock = threading.Lock()


def shortlist() -> Shortlist:
    with model_lock:
        if not model:
            model.append(Shortlist())
        return model[0]


# Running a step


def run(play: Play, action) -> None:
    """Does a step in the background. The page asks how it's going."""

    def work() -> None:
        before = play.game.sources.reader.name if play.game else ""
        try:
            action()
        except PROBLEMS as e:
            play.problem = str(e)
        except Exception:
            server.logger.exception("A step failed")
            play.problem = "Something unexpected went wrong. The server's window has the details."
        if play.game:
            now = play.game.sources.reader.name
            if before and now != before:
                play.game.notes.append(
                    f"{READERS.get(before, before)} isn't answering, so {READERS.get(now, now)} reads your answers now."
                )
        play.busy = False

    threading.Thread(target=work, daemon=True).start()


def start(play: Play) -> None:
    if os.environ.get("FINDER_PUBLIC") and main_name() == "claude":
        raise LLMError("The public version can't use Claude. Set LLM_PROVIDER to gemini or groq.")
    sources, book = setup.load(shortlist())
    sources.reader.use(play.reader)
    play.game = Game(sources, book, play.clue, play.knows_someone)
    play.game.start()


# What the page is told


def about(video: Video) -> dict:
    minutes, seconds = divmod(video.length, 60)
    hours, minutes = divmod(minutes, 60)
    length = f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"
    return {
        "id": video.id, "title": " ".join(video.title.split()), "channel": video.channel,
        "year": video.upload_date[:4], "length": length, "picture": video.thumbnail,
    }


def state(game_id: str, play: Play) -> dict:
    busy, game = play.busy, play.game  # busy first, so a finished step is never shown half done
    told = {
        "id": game_id, "turn": play.turn, "busy": busy, "problem": play.problem, "clue": play.clue,
        "knows": play.knows_someone, "step": "new", "status": "Getting ready", "notes": [],
    }
    if not game:
        return told | ({} if busy else {"step": "failed"})
    told |= {
        "step": game.step, "status": game.status or "Getting ready", "notes": list(game.notes),
        "round": game.round, "asked": game.asked, "reader": game.sources.reader.name,
        "known": [answer.text for answer in game.answers.values() if answer.text],
    }
    if busy:
        return told
    if game.step == "question":
        q = game.question
        told["question"] = {"id": q.id, "text": q.text, "type": q.type, "options": q.options}
        told |= {"progress": game.progress, "can_show": game.can_show}
    elif game.step == "faces":
        told["faces"] = [{"name": p.name, "picture": p.picture} for p in game.faces]
    elif game.step == "videos":
        told["shown"] = [about(s.video) | {"reason": s.reason} for s in game.shown]
    elif game.step == "over":
        told["found"] = about(game.videos[game.found]) if game.found else None
    return told


# Addresses


@server.get("/")
def page():
    return server.send_static_file("index.html")


@server.get("/privacy")
def privacy():
    return server.send_static_file("privacy.html")


@server.get("/api/setup")
def readers():
    """Who can read typed answers, for the menu."""
    ready = reader_names()
    offered = [n for n in READERS if n in ready or (n == "groq" and not os.environ.get("FINDER_PUBLIC"))]
    return jsonify({
        "readers": [{"id": n, "name": READERS[n], "ready": n in ready} for n in offered],
        "reader": ready[0] if ready else "",
    })


def text(value, longest: int) -> str:
    if not isinstance(value, str) or len(value) > longest:
        abort(400)
    return value.strip()


@server.post("/api/games")
def new_game():
    sent = request.get_json()
    clue = text(sent.get("clue"), LONGEST_CLUE)
    if not clue:
        abort(400)
    while len(games) >= MAX_GAMES:
        games.pop(next(iter(games)))
    game_id = secrets.token_urlsafe(12)
    play = games[game_id] = Play(clue, sent.get("knows") is True, text(sent.get("reader", ""), 20))
    run(play, lambda: start(play))
    return jsonify(state(game_id, play))


@server.get("/api/games/<game_id>")
def look(game_id: str):
    return jsonify(state(game_id, games.get(game_id) or abort(404)))


@server.post("/api/games/<game_id>/reader")
def change_reader(game_id: str):
    play = games.get(game_id) or abort(404)
    play.reader = text(request.get_json().get("reader"), 20)
    if play.game:
        play.game.sources.reader.use(play.reader)
    return jsonify(state(game_id, play))


@server.post("/api/games/<game_id>")
def act(game_id: str):
    """One thing the user did. An action from an old turn, or during a step, changes nothing."""
    play = games.get(game_id) or abort(404)
    sent = request.get_json()
    with play.lock:
        if not play.busy and play.game and sent.get("turn") == play.turn:
            action = find_action(play.game, sent)
            play.turn += 1
            play.busy, play.problem, play.game.status = True, "", ""
            run(play, action)
    return jsonify(state(game_id, play))


def find_action(game: Game, sent: dict):
    """The game method for what the page sent. Stops with a 400 if it doesn't fit the step."""
    kind, value = sent.get("action"), sent.get("value")
    if kind == "show" and game.can_show:
        return game.show_now
    if kind == "answer" and game.step == "question":
        picks, typed = sent.get("picks"), text(sent.get("typed", ""), LONGEST_ANSWER)
        allowed = [*game.question.options, NOT_SURE]
        if isinstance(picks, list) and all(p in allowed for p in picks) and (picks or typed):
            return lambda: game.answer(picks, typed)
    if game.step == "faces":
        if kind == "none":
            return game.reject_faces
        if kind == "face" and isinstance(value, int) and 0 <= value < len(game.faces):
            person = game.faces[value]
            return lambda: game.pick_face(person)
    if game.step == "videos":
        if kind in ("none", "wrong kind"):
            return lambda: game.reject(None, kind == "wrong kind")
        if kind in ("accept", "close") and value in [s.video.id for s in game.shown]:
            return lambda: game.accept(value) if kind == "accept" else game.reject(value)
    if kind == "retry" and game.step == "retry":
        return game.retry
    abort(400)


@server.after_request
def protect(reply):
    reply.headers["Content-Security-Policy"] = RULES
    reply.headers["X-Content-Type-Options"] = "nosniff"
    reply.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"  # YouTube's player needs the origin
    reply.headers["Cache-Control"] = "no-cache"
    return reply


def main() -> None:
    from waitress import serve

    host, port = os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", 8501))
    address = f"http://localhost:{port}"
    print(f"Video Finder is at {address}\nKeep this window open while you use it.", flush=True)
    if "--open" in sys.argv:
        threading.Timer(1, webbrowser.open, [address]).start()
    serve(server, host=host, port=port, threads=8)


if __name__ == "__main__":
    main()
