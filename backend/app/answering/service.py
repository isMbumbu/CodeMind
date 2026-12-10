"""Single-shot grounded answering over retrieved chunks.

This is the baseline the tool-calling agent will replace; it is kept so the agent can be
evaluated against it.
"""

import re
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
## Risks
Only concrete risks visible in the excerpts (a bug, a security or data problem, fragile code),
each with a citation. Omit this section rather than speculate.
## Recommendations
Only when the question asks for advice or a judgement, or a concrete problem is visible in the code.
## Not shown in the excerpts
What the answer could not verify from the excerpts.
Keep it concise. Use code blocks only for short, relevant snippets copied from the excerpts.
Never write HTML tags. Use a table only for short, comparable values; explain in bullets or prose.
"""


@dataclass(frozen=True)
class Answer:
    text: str
    sources: list[RetrievedChunk]


def format_context(chunks: list[RetrievedChunk]) -> str:
    return "\n\n".join(f"--- {c.path}:{c.start_line}-{c.end_line} ({c.language})\n{c.text}" for c in chunks)


# Some models (gpt-oss) cite with their own brackets, e.g. 【src/a.py:1-49】 or 【src/a.py:1-49†L3】.
_FOREIGN_CITATION = re.compile(
    r"【\s*([^\s【】:†]+):L?(\d+)(?:\s*[-\u2010-\u2015\u2212]\s*L?(\d+))?[^【】]*】"
)


# Dashes models put between line numbers: hyphen, non-breaking hyphen (gpt-oss), figure dash,
# en and em dash, horizontal bar, minus sign.
_DASHES = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"
_ODD_DASH_CITATION = re.compile(rf"\[([^\s\[\]:]+):L?(\d+)\s*[{_DASHES}]\s*L?(\d+)\]")


def normalize_citations(text: str) -> str:
    """Rewrite model-specific citations into the documented [path:start-end] form: foreign
    brackets such as 【path:1-49】, and typographic dashes between line numbers such as
    the non-breaking hyphen (U+2011)."""

    def bracket(match: re.Match[str]) -> str:
        path, start, end = match.group(1), match.group(2), match.group(3)
        return f"[{path}:{start}-{end}]" if end else f"[{path}:{start}]"

    text = _FOREIGN_CITATION.sub(bracket, text)
    return _ODD_DASH_CITATION.sub(bracket, text)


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
    return Answer(text=normalize_citations(chat_model.complete(messages)), sources=chunks)
