from functools import lru_cache
from typing import Protocol

import tiktoken


class Tokenizer(Protocol):
    def count(self, text: str) -> int: ...
    def count_many(self, texts: list[str]) -> list[int]: ...
    def truncate(self, text: str, max_tokens: int) -> str: ...


class TiktokenTokenizer:
    def __init__(self, model: str) -> None:
        try:
            self._enc = tiktoken.encoding_for_model(model)
        except KeyError:
            self._enc = tiktoken.get_encoding("cl100k_base")

    def count(self, text: str) -> int:
        return len(self._enc.encode_ordinary(text))

    def count_many(self, texts: list[str]) -> list[int]:
        return [len(tokens) for tokens in self._enc.encode_ordinary_batch(texts)]

    def truncate(self, text: str, max_tokens: int) -> str:
        tokens = self._enc.encode_ordinary(text)
        return text if len(tokens) <= max_tokens else self._enc.decode(tokens[:max_tokens])


@lru_cache
def get_tokenizer(model: str) -> TiktokenTokenizer:
    return TiktokenTokenizer(model)
