"""Asks Claude to label videos or people with the options from questions.json."""

import asyncio
import hashlib

from pydantic import BaseModel

from finder.llm.base import AnswerError, LLMProvider, ask, load_prompt
from finder.questions import Question
from finder.scoring import SETTINGS
from finder.youtube import Video

DESCRIPTION_CHARS = 400
COMMENTS = 6
COMMENT_CHARS = 150

# {question id: [(option, sureness), ...]}. A missing question is unknown.
Labels = dict[str, list[tuple[str, str]]]


class Item(BaseModel):
    number: int
    labels: list[str]


class Answer(BaseModel):
    items: list[Item]


def list_questions(questions: list[Question]) -> str:
    return "\n".join(
        f"{q.id}{' (pick any)' if q.type == 'pick any' else ''}: {q.text} {' / '.join(q.options)}"
        for q in questions
    )


def version(prompt: str, questions: list[Question]) -> str:
    """Changes when the prompt or questions do, so old labels aren't reused."""
    text = load_prompt(prompt) + list_questions(questions)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def read_labels(lines: list[str], questions: dict[str, Question]) -> Labels:
    """Skips anything that isn't a real question, option and sureness."""
    labels: Labels = {}
    for line in lines:
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != 3:
            continue
        qid, option, sureness = parts[0], parts[1], parts[2].lower()
        question = questions.get(qid)
        if not question or option not in question.options:
            continue
        if sureness not in SETTINGS["sureness"] or sureness == "unknown":
            continue
        have = labels.setdefault(qid, [])
        if not have or (question.type == "pick any" and option not in [o for o, _ in have]):
            have.append((option, sureness))
    return labels


async def label_items(
    provider: LLMProvider, prompt: str, questions: list[Question], texts: list[str]
) -> list[Labels]:
    """The labels for each text, in the same order. Batches run at the same time."""
    by_id = {q.id: q for q in questions}
    instructions = f"{load_prompt(prompt)}\nQuestions:\n{list_questions(questions)}"

    async def batch(texts: list[str]) -> list[Labels]:
        def check(answer: Answer) -> None:
            missing = set(range(1, len(texts) + 1)) - {item.number for item in answer.items}
            if missing:
                raise AnswerError(f"These numbers are missing: {sorted(missing)}")

        text = "\n\n".join(f"Number {n}\n{t}" for n, t in enumerate(texts, start=1))
        answer = await ask(provider, instructions, text, Answer, check)
        found = {item.number: read_labels(item.labels, by_id) for item in answer.items}
        return [found[n] for n in range(1, len(texts) + 1)]

    size = provider.batch
    batches = [batch(texts[i : i + size]) for i in range(0, len(texts), size)]
    return [labels for group in await asyncio.gather(*batches) for labels in group]


def describe(video: Video, comments: list[str]) -> str:
    """What Claude is told about a video."""
    lines = [
        f"Title: {video.title}",
        f"Channel: {video.channel}",
        f"Length: {video.length // 60} min {video.length % 60} s",
        f"Uploaded: {video.upload_date}",
        f"Description: {' '.join(video.description.split())[:DESCRIPTION_CHARS]}",
    ]
    if comments:
        lines.append("Top comments:")
        lines += [f"- {' '.join(c.split())[:COMMENT_CHARS]}" for c in comments[:COMMENTS]]
    return "\n".join(lines)
