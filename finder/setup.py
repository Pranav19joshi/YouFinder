"""Puts the real parts of the app together, for play.py, eval.py and app.py."""

from dotenv import load_dotenv

from finder.llm.providers import make_provider, reader_names
from finder.questions import QuestionBook, load_questions
from finder.reader import Reader
from finder.shortlist import Shortlist
from finder.sources import Sources
from finder.store import Store
from finder.youtube import YouTube


def load(shortlist: Shortlist | None = None) -> tuple[Sources, QuestionBook]:
    """Raises LLMError, YouTubeError or QuestionsError when something isn't set up."""
    load_dotenv()
    book = load_questions()
    youtube = YouTube()
    make_provider()  # checks the setup before anything slow starts
    reader = Reader(reader_names(), make_provider)
    return Sources(book, Store(), youtube, make_provider, shortlist or Shortlist(), reader), book
