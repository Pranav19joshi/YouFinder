"""Works out which options a typed answer means, as chances.

Try it: uv run python -m finder.reader place "by a lake, or maybe a river"
"""

import asyncio
import sys
from collections.abc import Callable
from datetime import date

from dotenv import load_dotenv
from pydantic import BaseModel

from finder.llm.base import AnswerError, LLMError, LLMProvider, ask, load_prompt
from finder.questions import Question, load_questions

LONGEST_WAIT = 30  # seconds; the user is waiting, so give up sooner than elsewhere
BACKUP_WAIT = 10  # when another AI can take over
# These say too little to count for or against a video.
SKIPPED = {"Something else"}


class Match(BaseModel):
    option: str
    percent: int


class Reading(BaseModel):
    matches: list[Match]


async def read_answer(
    provider: LLMProvider, clue: str, question: Question, typed: str, wait: float = LONGEST_WAIT
) -> dict[str, float]:
    """{option: chance}. What's missing from 1 means "can't tell". Raises LLMError."""
    options = [o for o in question.options if o not in SKIPPED]

    def check(reading: Reading) -> None:
        for match in reading.matches:
            if match.option not in options:
                raise AnswerError(f"'{match.option}' isn't one of the options.")
            if not 0 <= match.percent <= 100:
                raise AnswerError("Each percent must be from 0 to 100.")

    text = "\n".join([
        f"Today: {date.today().isoformat()}",
        f"Their description of the video: {clue}",
        f"Question ({'pick any' if question.type == 'pick any' else 'pick one'}): {question.text}",
        f"Options: {' / '.join(options)}",
        f"Typed answer: {typed}",
    ])
    try:
        async with asyncio.timeout(wait):
            reading = await ask(provider, load_prompt("read_answer"), text, Reading, check)
    except TimeoutError as e:
        raise LLMError(f"{provider.name} took too long to read the answer.") from e
    chances = {m.option: m.percent / 100 for m in reading.matches if m.percent}
    total = sum(chances.values())
    if question.type != "pick any" and total > 1:
        chances = {option: chance / total for option, chance in chances.items()}
    return chances


class Reader:
    """Reads typed answers with one AI, and moves to the next one if it fails."""

    def __init__(self, names: list[str], make_provider: Callable[[str], LLMProvider]) -> None:
        self.names = names
        self.name = names[0] if names else ""
        self._make_provider = make_provider

    def use(self, name: str) -> None:
        if name in self.names:
            self.name = name

    def read(self, clue: str, question: Question, typed: str) -> dict[str, float]:
        """Raises the last AI's LLMError when none of them can."""
        problem = LLMError("No AI is set up to read typed answers.")
        for name in sorted(self.names, key=lambda n: n != self.name):
            wait = BACKUP_WAIT if name != "claude" and len(self.names) > 1 else LONGEST_WAIT
            try:
                chances = asyncio.run(read_answer(self._make_provider(name), clue, question, typed, wait))
            except LLMError as e:
                problem = e
                continue
            self.name = name  # stay with the one that works
            return chances
        raise problem


def main() -> None:
    from finder.llm.providers import make_provider, reader_names

    sys.stdout.reconfigure(encoding="utf-8")
    questions = load_questions().questions
    if len(sys.argv) != 3 or sys.argv[1] not in questions:
        sys.exit(__doc__)
    load_dotenv()
    try:
        reader = Reader(reader_names(), make_provider)
        chances = reader.read("", questions[sys.argv[1]], sys.argv[2])
    except LLMError as e:
        sys.exit(str(e))
    print(f"Read by {reader.name}:")
    for option, chance in chances.items():
        print(f"  {chance:>4.0%}  {option}")
    if questions[sys.argv[1]].type != "pick any":
        print(f"  {1 - sum(chances.values()):>4.0%}  can't tell")


if __name__ == "__main__":
    main()
