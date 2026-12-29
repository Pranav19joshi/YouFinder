"""Turns a clue into YouTube search phrases.

Try it: uv run python -m finder.queries "man falls off a boat while waving"
"""

import asyncio
import sys

from dotenv import load_dotenv
from pydantic import BaseModel

from finder.llm.base import AnswerError, LLMError, LLMProvider, ask, load_prompt
from finder.llm.providers import make_provider

LONGEST_PHRASE = 100  # characters


class Phrases(BaseModel):
    phrases: list[str]


def check_phrases(phrases: list[str], count: int, used: list[str] = ()) -> None:
    """Raises AnswerError, whose message goes back to the model for one retry."""
    if len(phrases) != count:
        raise AnswerError(f"Write exactly {count} phrases, not {len(phrases)}.")
    seen = {frozenset(phrase.casefold().split()) for phrase in used}
    for phrase in phrases:
        if not phrase.strip():
            raise AnswerError("A phrase is empty.")
        if len(phrase) > LONGEST_PHRASE:
            raise AnswerError(f"This phrase is too long: {phrase}")
        words = frozenset(phrase.casefold().split())  # ignores capitals and word order
        if words in seen:
            raise AnswerError(f"This phrase repeats another one: {phrase}")
        seen.add(words)


async def make_phrases(
    provider: LLMProvider,
    clue: str,
    answers: dict[str, str] | None = None,
    count: int = 4,
    used: list[str] = (),
) -> list[str]:
    """answers: {question text: the user's answer}. used: phrases already searched in this game."""
    lines = [f"Number of phrases: {count}", f"Clue: {clue}"]
    if answers:
        lines += ["Answers so far:", *(f"- {q} {a}" for q, a in answers.items())]
    if used:
        lines += ["Already searched, and the video wasn't found:", *(f"- {p}" for p in used)]
    result = await ask(
        provider,
        load_prompt("queries"),
        "\n".join(lines),
        Phrases,
        check=lambda answer: check_phrases(answer.phrases, count, used),
    )
    return [phrase.strip() for phrase in result.phrases]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # for phrases in other scripts
    load_dotenv()
    clue = " ".join(sys.argv[1:]).strip() or input("What happened, or what was said? ").strip()
    if not clue:
        sys.exit("Type a clue first.")
    try:
        phrases = asyncio.run(make_phrases(make_provider(), clue))
    except LLMError as e:
        sys.exit(str(e))
    for number, phrase in enumerate(phrases, start=1):
        print(f"{number}. {phrase}")


if __name__ == "__main__":
    main()
