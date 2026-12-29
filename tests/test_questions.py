import json

import pytest

from finder.questions import QUESTIONS_FILE, QuestionsError, load_questions


@pytest.fixture
def data():
    return json.loads(QUESTIONS_FILE.read_text(encoding="utf-8"))


def error_for(tmp_path, content):
    path = tmp_path / "questions.json"
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
    with pytest.raises(QuestionsError) as error:
        load_questions(path)
    return str(error.value)


def test_the_real_file_is_valid():
    book = load_questions()
    assert [q.id for q in book.start] == ["clue", "knows"]
    assert len(book.branch("knows_someone")) == len(book.branch("knows_nobody")) == 30
    assert book.branch("knows_nobody")[0].id == "going_on"


@pytest.mark.parametrize("field", ["text", "type"])
def test_missing_field_names_the_question(tmp_path, data, field):
    del data["questions"]["mood"][field]
    message = error_for(tmp_path, data)
    assert "mood" in message and field in message


def test_too_few_options(tmp_path, data):
    data["questions"]["mood"]["options"] = ["Funny"]
    message = error_for(tmp_path, data)
    assert "mood" in message and "at least two options" in message


def test_unknown_question_in_order(tmp_path, data):
    data["order"]["knows_nobody"].append("moood")
    assert "moood" in error_for(tmp_path, data)


def test_broken_json_gives_the_line(tmp_path):
    assert "line 2" in error_for(tmp_path, '{"always_add": "Not sure",\n oops}')


def test_missing_file(tmp_path):
    with pytest.raises(QuestionsError, match="missing"):
        load_questions(tmp_path / "nothing.json")
