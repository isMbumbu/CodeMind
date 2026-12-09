"""Single-shot grounded answering over retrieved chunks.

This is the baseline the tool-calling agent will replace; it is kept so the agent can be
evaluated against it.
"""

from dataclasses import dataclass

from app.answering.llm import ChatMessage, ChatModel
from app.retrieval.search import RetrievedChunk

NO_EVIDENCE_ANSWER = (
    "I couldn't find code in this repository that is relevant enough to answer that. "
    "Try naming a specific file, function or feature."
)

SYSTEM_PROMPT = (
    "You answer questions about a software repository using ONLY the excerpts provided. "
    "If the excerpts do not support an answer, say so plainly. "
    "Cite evidence inline as [path:start-end] using the exact paths and line ranges given. "
    "Never invent files, symbols, or behavior that the excerpts do not show."
)


@dataclass(frozen=True)
class Answer:
    text: str
    sources: list[RetrievedChunk]


def format_context(chunks: list[RetrievedChunk]) -> str:
    return "\n\n".join(f"--- {c.path}:{c.start_line}-{c.end_line} ({c.language})\n{c.text}" for c in chunks)


def answer_question(question: str, chunks: list[RetrievedChunk], chat_model: ChatModel) -> Answer:
    if not chunks:
        return Answer(text=NO_EVIDENCE_ANSWER, sources=[])
    messages: list[ChatMessage] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": f"Question: {question}\n\nRepository excerpts:\n{format_context(chunks)}",
        },
    ]
    return Answer(text=chat_model.complete(messages), sources=chunks)
