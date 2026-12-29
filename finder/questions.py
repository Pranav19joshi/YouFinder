"""Loads data/questions.json and checks it, so mistakes show up at the start."""

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

QUESTIONS_FILE = Path(__file__).resolve().parent.parent / "data" / "questions.json"


class QuestionsError(Exception):
    """questions.json is missing or broken. The message is shown to the user."""


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")  # catches misspelt fields

    id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    type: Literal["typed", "pick one", "pick any", "faces"]
    # What the answer is used for. The two opening questions have none.
    scores: Literal["video", "person", "words", "facts"] | None = None
    options: list[str] = []

    @model_validator(mode="after")
    def check_options(self):
        if self.type != "typed" and len(self.options) < 2:
            raise ValueError("needs at least two options")
        if len(set(self.options)) != len(self.options):
            raise ValueError("has the same option twice")
        return self


class QuestionBook(BaseModel):
    always_add: str  # the "Not sure" option
    always_first: int  # how many questions are asked in fixed order
    start: list[Question]
    questions: dict[str, Question]
    order: dict[Literal["knows_someone", "knows_nobody"], list[str]]

    @model_validator(mode="before")
    @classmethod
    def add_ids(cls, data):
        """A question's id is its key in the file."""
        if isinstance(data, dict) and isinstance(data.get("questions"), dict):
            questions = {
                qid: {**q, "id": qid} if isinstance(q, dict) else q
                for qid, q in data["questions"].items()
            }
            data = {**data, "questions": questions}
        return data

    @model_validator(mode="after")
    def check_order(self):
        for branch in ("knows_someone", "knows_nobody"):
            ids = self.order.get(branch, [])
            if not ids:
                raise ValueError(f"order has no questions for {branch}")
            if unknown := [qid for qid in ids if qid not in self.questions]:
                raise ValueError(f"{branch} lists unknown questions: {', '.join(unknown)}")
            if len(set(ids)) != len(ids):
                raise ValueError(f"{branch} lists a question twice")
        return self

    def branch(self, name: str) -> list[Question]:
        """The questions of one branch, in order."""
        return [self.questions[qid] for qid in self.order[name]]


def load_questions(path: Path = QUESTIONS_FILE) -> QuestionBook:
    try:
        return QuestionBook.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError as e:
        raise QuestionsError(f"{path} is missing.") from e
    except json.JSONDecodeError as e:
        raise QuestionsError(f"{path.name} isn't valid JSON: line {e.lineno}, {e.msg}.") from e
    except ValidationError as e:
        problems = [
            f"  {' > '.join(map(str, error['loc'])) or 'file'}: {error['msg']}"
            for error in e.errors()
        ]
        raise QuestionsError("\n".join([f"{path.name} has mistakes:", *problems])) from e
