import logging
from typing import Protocol, TypedDict

import openai
from openai import OpenAI

logger = logging.getLogger(__name__)


class ChatMessage(TypedDict):
    role: str
    content: str


class LLMError(Exception):
    pass


class ChatModel(Protocol):
    model: str

    def complete(self, messages: list[ChatMessage]) -> str: ...


class OpenAIChatModel:
    def __init__(self, client: OpenAI, model: str) -> None:
        self.client = client
        self.model = model

    def complete(self, messages: list[ChatMessage]) -> str:
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                temperature=0,
                messages=messages,  # type: ignore[arg-type]
            )
        except openai.OpenAIError as exc:
            logger.exception("Chat completion failed")
            raise LLMError(f"Language model error: {type(exc).__name__}") from exc
        usage = response.usage
        if usage is not None:
            logger.info(
                "chat completion model=%s prompt_tokens=%d completion_tokens=%d",
                self.model,
                usage.prompt_tokens,
                usage.completion_tokens,
            )
        return response.choices[0].message.content or ""
