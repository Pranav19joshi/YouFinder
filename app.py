"""The web page. All the game logic is in finder/game.py. Run: uv run python -m streamlit run app.py"""

import html
import os
import re
import secrets

import streamlit as st

from finder import setup
from finder.game import Game
from finder.llm.base import LLMError
from finder.questions import QuestionsError
from finder.scoring import NOT_SURE
from finder.shortlist import Shortlist
from finder.youtube import YouTubeError, load_picture

PROBLEMS = (LLMError, YouTubeError, QuestionsError)
MAX_GAMES = 50  # kept in memory; the oldest goes first


@st.cache_resource(show_spinner=False)
def shortlist() -> Shortlist:
    """Shared by everyone, because the model is slow to load."""
    return Shortlist()


@st.cache_resource
def games() -> dict[str, Game]:
    """Kept outside the session, so refreshing the page doesn't lose a game."""
    return {}


@st.cache_data(ttl=86400, max_entries=300, show_spinner=False)
def face(name: str, url: str) -> bytes | str:
    """The person's picture, or their initial when there isn't one."""
    picture = load_picture(url) if url else None
    if picture:
        return picture
    initial = html.escape(name[:1].upper())
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 240"><rect width="240" height="240" fill="#e6ecf5"/>'
        f'<text x="120" y="155" font-size="100" font-family="sans-serif" text-anchor="middle" fill="#1a5fa8">{initial}</text></svg>'
    )


def safe(text: str) -> str:
    """Stops titles from being read as formatting."""
    return re.sub(r"([\\`*_{}\[\]()#+!|~$<>:-])", r"\\\1", " ".join(text.split()))


def do(turn: int, action, *args) -> None:
    """A button was pressed. A second click on an old button is ignored."""
    if turn == st.session_state.turn and "action" not in st.session_state:
        st.session_state.action = (action, args)


def button(label: str, action, *args, **options) -> None:
    turn = st.session_state.turn
    st.button(label, key=f"{turn}-{options.pop('key', label)}", on_click=do, args=(turn, action, *args), **options)


def run_action() -> None:
    """Does what the last button asked for, with a message while it's working."""
    if "action" not in st.session_state:
        return
    action, args = st.session_state.pop("action")
    st.session_state.turn += 1
    st.session_state.problem = ""
    try:
        with st.spinner("Working on it. Searching can take up to a minute..."):
            action(*args)
    except PROBLEMS as e:
        st.session_state.problem = str(e)
    st.rerun()


def new_game(clue: str, knows_someone: bool) -> None:
    if os.environ.get("FINDER_PUBLIC") and (os.environ.get("LLM_PROVIDER") or "claude") == "claude":
        raise LLMError("The public version can't use Claude. Set LLM_PROVIDER to gemini or groq.")
    sources, book = setup.load(shortlist())
    game = Game(sources, book, clue, knows_someone)
    while len(games()) >= MAX_GAMES:
        games().pop(next(iter(games())))
    game_id = secrets.token_urlsafe(12)
    games()[game_id] = game
    st.query_params["game"] = game_id
    game.start()


def leave_game() -> None:
    games().pop(st.query_params.get("game"), None)
    st.query_params.clear()


def show_start() -> None:
    st.title("Video Finder")
    st.write("Half remember a YouTube video? Describe it, answer a few quick questions, and I'll look for it.")
    clue = st.text_area(
        "What happened, or what was said?", max_chars=500,
        placeholder="A man waves from a boat, then falls in",
    )
    knows = st.radio("Do you know anyone in it, even a little?", ["No", "Yes"], horizontal=True)
    if st.button("Find it", type="primary"):
        if clue.strip():
            do(st.session_state.turn, new_game, clue.strip(), knows == "Yes")
            st.rerun()
        st.warning("Describe the video first.")


def show_question(game: Game) -> None:
    question = game.question
    st.caption(f"Round {game.round}, question {game.asked + 1}")
    st.header(question.text)
    turn = st.session_state.turn

    if question.type == "typed":
        with st.form(f"form-{turn}", border=False):
            typed = st.text_input("Your answer", max_chars=200)
            sent = st.form_submit_button("Continue", type="primary")
        if sent:
            do(turn, game.answer, [], typed)
            st.rerun()
        button("Skip", game.answer, [NOT_SURE])
        return
    if question.type == "pick any":
        picks = [o for o in question.options if st.checkbox(o, key=f"{turn}-{o}")]
        button("Continue", game.answer, picks, type="primary")
        button(NOT_SURE, game.answer, [NOT_SURE])
        return

    columns = st.columns(2)
    normal = [o for o in question.options if o != "Something else"]
    for number, option in enumerate(normal):
        with columns[number % 2]:
            button(option, game.answer, [option], width="stretch")
    button(NOT_SURE, game.answer, [NOT_SURE], width="stretch")
    if "Something else" in question.options:
        with st.expander("Something else"):
            detail = st.text_input("What was it? (optional)", max_chars=200, key=f"{turn}-detail")
            button("Send", game.answer, ["Something else"], detail)


def show_faces(game: Game) -> None:
    st.header("Do you see them here?")
    for start in range(0, len(game.faces), 3):
        for column, person in zip(st.columns(3), game.faces[start : start + 3]):
            with column.container(border=True):
                st.image(face(person.name, person.picture), width="stretch")
                button(person.name, game.pick_face, person, width="stretch")
    button("None of them", game.reject_faces, width="stretch")


def show_videos(game: Game) -> None:
    st.caption(f"Round {game.round}")
    st.header("Is it one of these?")
    for item in game.shown:
        video = item.video
        with st.container(border=True):
            picture, about = st.columns([2, 3])
            if video.thumbnail:
                picture.image(video.thumbnail, width="stretch")
            about.markdown(f"**[{safe(video.title)}](https://www.youtube.com/watch?v={video.id})**")
            about.caption(f"{safe(video.channel)}, {video.upload_date[:4]}")
            about.write(safe(item.reason))
            with about:
                yes, close = st.columns(2)
                with yes:
                    button("Yes, this is it", game.accept, video.id, key=f"yes-{video.id}", type="primary", width="stretch")
                with close:
                    button("Close, but not it", game.reject, video.id, key=f"close-{video.id}", width="stretch")
    button("None of these", game.reject, width="stretch")
    button("None, and it's the wrong kind of video", game.reject, None, True, width="stretch")


def show_end(game: Game) -> None:
    if game.found:
        video = game.videos[game.found]
        st.header("Found it")
        st.video(f"https://www.youtube.com/watch?v={video.id}")
        st.markdown(f"**{safe(video.title)}**")
        st.write(f"It took {game.asked} questions and {game.round} round{'s' if game.round > 1 else ''}.")
    else:
        st.header("Sorry, I couldn't find it")
        st.write("Try again with a different detail: exact words, a place, or who was in it.")
    button("Look for another video", leave_game, type="primary")


def show_retry(game: Game) -> None:
    st.header("Something went wrong")
    st.write("Your answers are safe.")
    button("Try again", game.retry, type="primary")


def main() -> None:
    st.set_page_config(page_title="Video Finder", page_icon=":material/video_search:")
    st.session_state.setdefault("turn", 0)
    run_action()

    game = games().get(st.query_params.get("game"))
    if problem := st.session_state.get("problem"):
        st.error(problem)
    if not game:
        show_start()
    else:
        for note in game.notes:
            st.info(note)
        show = {
            "question": show_question, "faces": show_faces, "videos": show_videos,
            "retry": show_retry, "over": show_end,
        }
        show[game.step](game)
        if game.step != "over":
            st.divider()
            button("Start again", leave_game)

    st.caption(
        "Videos and pictures come from YouTube, through YouTube API Services."
        " [YouTube Terms of Service](https://www.youtube.com/t/terms)"
    )
    st.page_link("pages/privacy.py", label="Privacy")


main()
