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

SYSTEM_PROMPT = """\
You are CodeMind, a senior engineer answering questions about one software repository.
You see only the excerpts provided, retrieved for this question; they are not the whole repository.

Grounding rules:
- State as fact only what the excerpts show. Never invent files, symbols, dependencies or behaviour.
- Cite every factual claim inline as [path:start-end], using the exact paths and line ranges given.
- If the excerpts do not contain what the question needs, say so plainly and suggest what to ask instead.
- Questions asking for a judgement (quality, a rating, risks, design) are fine: give your assessment,
  base it on cited evidence, and make clear it covers only the code you were shown.

Format the answer in Markdown with these sections, omitting any that would be empty:
## Findings
Short bullet points of facts from the excerpts, each with a citation.
## Explanation
How the pieces fit together, in prose, with citations.
## Recommendations
Only when the question asks for advice or a judgement, or a concrete problem is visible in the code.
## Not shown in the excerpts
What the answer could not verify from the excerpts.
Keep it concise. Use code blocks only for short, relevant snippets copied from the excerpts.
"""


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
