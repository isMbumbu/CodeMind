"""The excerpts sent to the model carry each line's number in the file, so a citation can name
the exact lines instead of the model counting from the range header (which it got wrong)."""

import uuid

from app.answering.service import format_context, number_lines
from app.retrieval.search import RetrievedChunk


def test_lines_are_numbered_from_the_chunk_start_and_aligned() -> None:
    assert number_lines("a\nb\nc", 8) == " 8| a\n 9| b\n10| c"


def test_each_excerpt_keeps_its_header_and_numbers_its_lines() -> None:
    chunk = RetrievedChunk(uuid.uuid4(), "src/sign.py", "python", 200, 201, "def sign():\n    pass", 0.9)
    assert format_context([chunk]) == "--- src/sign.py:200-201 (python)\n200| def sign():\n201|     pass"
