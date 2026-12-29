"""The interface every provider follows, and the shared retry rules."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Protocol, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

PROMPTS_DIR = Path(__file__).resolve().parent.parent.parent / "prompts"
RETRY_WAITS = (5, 15, 30, 60)  # seconds, for rate limits and server errors
LONGEST_WAIT = 120  # seconds; a longer one means a daily limit
TIMEOUT = 120  # seconds, for one request

log = logging.getLogger(__name__)


class LLMError(Exception):
    """The provider failed, or its answer was invalid twice. Shown to the user."""


class AnswerError(ValueError):
    """The answer fits the schema but breaks a rule. The message goes back to the model."""


class CallError(Exception):
    """One failed request. No status means the connection failed or timed out."""

    def __init__(self, message: str, status: int | None = None, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after

    @property
    def temporary(self) -> bool:
        if self.status == 429:
            return "per day" not in str(self) and (self.retry_after or 0) <= LONGEST_WAIT
        return self.status is None or self.status >= 500


class LLMProvider(Protocol):
    name: str
    model: str
    batch: int  # items labelled in one call
    tokens: int  # used so far, for all calls

    async def run(self, prompt: str, text: str, schema: type[T]) -> T:
        """Raises pydantic.ValidationError when the answer doesn't fit the schema."""
        ...


def load_prompt(name: str) -> str:
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")


async def with_retries(name: str, send: Callable[[], Awaitable[str]]) -> str:
    """send makes one request and raises CallError when it fails."""
    for wait in (*RETRY_WAITS, None):
        try:
            return await send()
        except CallError as e:
            if wait is None or not e.temporary:
                raise LLMError(f"{name} error: {e}") from e
            wait = max(wait, e.retry_after or 0)
            log.warning("%s is busy or unreachable (%s). Trying again in %.0fs.", name, e.status or "no answer", wait)
            await asyncio.sleep(wait)
    raise AssertionError("unreachable")


async def ask(
    provider: LLMProvider,
    prompt: str,
    text: str,
    schema: type[T],
    check: Callable[[T], None] = lambda answer: None,
) -> T:
    """One call, plus one retry that tells the model what was wrong. check raises AnswerError."""

    async def attempt(instructions: str) -> T:
        answer = await provider.run(instructions, text, schema)
        check(answer)
        return answer

    try:
        return await attempt(prompt)
    except (ValidationError, AnswerError) as first:
        retry = f"{prompt}\n\nYour last answer was invalid. Fix this and answer again:\n{first}"
    try:
        return await attempt(retry)
    except (ValidationError, AnswerError) as second:
        raise LLMError(f"{provider.name} gave an invalid answer twice: {second}") from second
