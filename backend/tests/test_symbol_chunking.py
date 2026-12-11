"""Chunks follow definitions: a function that fits is never cut, neighbours merge, a large class
splits between its methods, and only an oversized single definition falls back to windows.
Definitions come from the real analyser, so the line ranges are the ones indexing would use."""

from app.analysis.service import analyze_file
from app.ingestion.chunking import Definition, TextChunk, symbol_chunks
from app.ingestion.tokens import get_tokenizer

TOKENIZER = get_tokenizer("text-embedding-3-small")


def definitions(path: str, content: str) -> list[Definition]:
    facts = analyze_file(path, "python", content)
    assert facts is not None
    return [Definition(s.qualname, s.start_line, s.end_line, s.parent) for s in facts.symbols]


def chunks(content: str, max_lines: int = 20, max_tokens: int = 1200) -> list[TextChunk]:
    return symbol_chunks(
        content,
        definitions("m.py", content),
        max_lines=max_lines,
        overlap=3,
        max_tokens=max_tokens,
        tokenizer=TOKENIZER,
    )


def function(name: str, body_lines: int) -> str:
    return f"def {name}():\n" + "".join(f"    x{i} = {i}\n" for i in range(body_lines)) + "    return x0\n"


def ranges(found: list[TextChunk]) -> list[tuple[int, int]]:
    return [(c.start_line, c.end_line) for c in found]


def test_functions_are_never_cut_and_small_neighbours_merge() -> None:
    # Three 9-line functions with a blank line between: a 20-line window would cut the third one.
    content = "import os\n\n" + "\n".join(function(n, 7) for n in ("a", "b", "c"))
    # a is lines 3-11, b 13-21, c 23-31. Windows of 20 lines would cut b at line 20.
    found = chunks(content)
    assert ranges(found) == [(1, 12), (13, 31)]
    lines = content.splitlines()
    for c in found:
        assert c.text == "\n".join(lines[c.start_line - 1 : c.end_line])


def test_every_line_is_covered_once_when_everything_fits() -> None:
    content = "import os\n\n" + "\n".join(function(n, 3) for n in ("a", "b", "c", "d", "e"))
    found = chunks(content)
    covered = [line for c in found for line in range(c.start_line, c.end_line + 1)]
    assert covered == list(range(1, len(content.splitlines()) + 1))


def test_a_large_class_is_split_between_its_methods() -> None:
    methods = "".join(
        "    " + line + "\n" for m in ("one", "two", "three") for line in function(m, 8).splitlines()
    )
    content = "class Big:\n" + methods
    found = chunks(content)
    defs = {d.qualname: d for d in definitions("m.py", content)}
    # one (lines 2-11) goes with the class line; two and three (12-31) fit together. No method is cut.
    assert ranges(found) == [(1, 11), (12, 31)]
    assert (defs["Big.two"].start_line, defs["Big.three"].end_line) == (12, 31)


def test_an_oversized_function_falls_back_to_windows_inside_it() -> None:
    content = "import os\n\n" + function("huge", 40) + "\n" + function("small", 2)
    # huge is lines 3-44: too long for one chunk, so windows inside it (with overlap) that stop at
    # its last line; the import before it and the function after it stay whole.
    found = chunks(content)
    assert ranges(found) == [(1, 2), (3, 22), (20, 39), (37, 44), (45, 49)]
    assert "def small" in found[-1].text


def test_no_definitions_and_empty_files() -> None:
    assert symbol_chunks("", [], max_lines=20, overlap=3, max_tokens=1200, tokenizer=TOKENIZER) == []
    found = symbol_chunks("a = 1\nb = 2\n", [], max_lines=20, overlap=3, max_tokens=1200, tokenizer=TOKENIZER)
    assert ranges(found) == [(1, 2)]


def test_the_strategy_is_part_of_the_index_signature_and_windows_keep_the_old_one() -> None:
    from types import SimpleNamespace

    from app.core.config import Settings
    from app.ingestion.pipeline import index_signature

    embedder = SimpleNamespace(model="nomic-embed-text")
    store = SimpleNamespace(dimension=768, collection="chunks")
    window = Settings(_env_file=None)  # type: ignore[call-arg]
    symbol = Settings(_env_file=None, chunking_strategy="symbol")  # type: ignore[call-arg]
    assert window.chunking_strategy == "window"
    # Snapshots indexed before the setting existed keep being reused with the default.
    assert index_signature(window, embedder, store) != index_signature(symbol, embedder, store)  # type: ignore[arg-type]
    from app.ingestion import pipeline

    assert pipeline.CHUNKER_VERSION == "window-v1"
