"""The chat stays on the repository, remembers the last few turns, and never answers without evidence."""

import uuid

from app.answering.service import (
    GREETING_ANSWER,
    MAX_HISTORY_TURNS,
    NO_EVIDENCE_ANSWER,
    OFF_TOPIC_ANSWER,
    Turn,
    answer_question,
    retrieval_query,
)
from app.retrieval.search import RetrievedChunk
from tests.fakes import FakeChatModel


def chunk() -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        path="src/app/auth.py",
        start_line=1,
        end_line=20,
        language="python",
        text="def authenticate(user, password): ...",
        score=0.8,
    )


def test_off_topic_reply_becomes_a_polite_refusal_without_sources() -> None:
    answer = answer_question("Write me a poem about the sea", [chunk()], FakeChatModel("OFF_TOPIC"))
    assert answer.scope == "off_topic"
    assert answer.text == OFF_TOPIC_ANSWER
    assert answer.sources == []


def test_off_topic_is_recognised_with_formatting_around_it() -> None:
    answer = answer_question("capital of France?", [chunk()], FakeChatModel("**OFF_TOPIC**."))
    assert answer.scope == "off_topic"


def test_on_topic_answers_keep_their_sources() -> None:
    answer = answer_question(
        "How does login work?", [chunk()], FakeChatModel("It checks [src/app/auth.py:1-20].")
    )
    assert answer.scope == "repository"
    assert answer.sources and "auth.py" in answer.text


def test_without_evidence_the_model_only_picks_a_fixed_reply() -> None:
    assert answer_question("hi", [], FakeChatModel("GREETING")).text == GREETING_ANSWER
    off = answer_question("who won the world cup", [], FakeChatModel("OFF_TOPIC"))
    assert (off.text, off.scope) == (OFF_TOPIC_ANSWER, "off_topic")
    # Whatever else the model says, it is never shown: no code means no claims about code.
    invented = answer_question("where is billing?", [], FakeChatModel("Billing lives in billing.py"))
    assert invented.text == NO_EVIDENCE_ANSWER


def test_recent_turns_are_sent_as_conversation_context() -> None:
    model = FakeChatModel("Tested in [src/app/auth.py:1-20].")
    history = [Turn(f"question {i}", f"answer {i}") for i in range(5)]
    answer_question("and where is it tested?", [chunk()], model, history)
    messages = model.calls[0]
    assert messages[0]["role"] == "system" and "OFF_TOPIC" in messages[0]["content"]
    past = messages[1:-1]
    assert len(past) == 2 * MAX_HISTORY_TURNS
    assert past[0]["content"] == "Question: question 2" and past[-1]["content"] == "answer 4"
    assert "Repository excerpts" in messages[-1]["content"]


def test_short_follow_ups_are_searched_with_the_previous_question() -> None:
    history = [Turn("How does login work?", "...")]
    assert (
        retrieval_query("and where is it tested?", history) == "How does login work?\nand where is it tested?"
    )
    long = "Explain in detail how the indexing pipeline handles very large repositories with many files"
    assert retrieval_query(long, history) == long
    assert retrieval_query("and tests?", []) == "and tests?"


def test_a_reply_that_cites_nothing_lists_no_sources() -> None:
    answer = answer_question("hi", [chunk()], FakeChatModel("Hello! Ask me about this repository."))
    assert answer.scope == "repository" and answer.sources == []
