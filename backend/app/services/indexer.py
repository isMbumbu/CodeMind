import hashlib, os, tempfile, subprocess
from pathlib import Path
from openai import OpenAI
from qdrant_client import QdrantClient, models
from app.core.config import settings

SKIP_DIRS = {".git", "node_modules", "dist", "build", ".next", "venv", ".venv", "__pycache__", "coverage", "vendor"}
SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock"}

class IndexingError(Exception): pass

def chunks_for(text: str, size: int | None = None, overlap: int | None = None):
    lines = text.splitlines()
    size, overlap = size or settings.chunk_size, overlap or settings.chunk_overlap
    start = 0
    while start < len(lines):
        end = min(start + size, len(lines))
        yield start + 1, end, "\n".join(lines[start:end])
        if end == len(lines): break
        start = max(start + 1, end - overlap)

def _clients():
    if not settings.openai_api_key: raise IndexingError("OPENAI_API_KEY is required to create embeddings.")
    return OpenAI(api_key=settings.openai_api_key), QdrantClient(url=settings.qdrant_url)

def index_github(source_url: str) -> dict:
    if not source_url.startswith(("https://github.com/", "http://github.com/")):
        raise IndexingError("Only public GitHub HTTPS URLs are supported.")
    with tempfile.TemporaryDirectory(prefix="codemind-") as temp:
        target = Path(temp) / "repo"
        try:
            subprocess.run(["git", "clone", "--depth", "1", source_url, str(target)], check=True, capture_output=True, timeout=180)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as exc:
            raise IndexingError("Could not clone that public repository. Check the URL and try again.") from exc
        files = []
        for path in target.rglob("*"):
            if not path.is_file() or any(part in SKIP_DIRS for part in path.relative_to(target).parts): continue
            if path.name in SKIP_NAMES or path.stat().st_size > settings.max_file_bytes: continue
            try: content = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError): continue
            if "\x00" in content: continue
            files.append((path.relative_to(target).as_posix(), content))
        if not files: raise IndexingError("No readable source files found in the repository.")
        openai, qdrant = _clients()
        qdrant.create_collection(settings.qdrant_collection, vectors_config=models.VectorParams(size=1536, distance=models.Distance.COSINE), timeout=30) if not qdrant.collection_exists(settings.qdrant_collection) else None
        points, chunk_count = [], 0
        for path, content in files:
            for start, end, text in chunks_for(content):
                if not text.strip(): continue
                vector = openai.embeddings.create(model=settings.embedding_model, input=text).data[0].embedding
                point_id = hashlib.md5(f"{source_url}:{path}:{start}".encode()).hexdigest()
                points.append(models.PointStruct(id=point_id, vector=vector, payload={"repo_url": source_url, "path": path, "start_line": start, "end_line": end, "text": text}))
                chunk_count += 1
                if len(points) >= 64: qdrant.upsert(settings.qdrant_collection, points=points); points = []
        if points: qdrant.upsert(settings.qdrant_collection, points=points)
        return {"name": source_url.rstrip("/").split("/")[-1], "source_url": source_url, "files": len(files), "chunks": chunk_count}

def search_code(repo_url: str, query: str, limit: int = 6):
    openai, qdrant = _clients()
    if not qdrant.collection_exists(settings.qdrant_collection): return []
    vector = openai.embeddings.create(model=settings.embedding_model, input=query).data[0].embedding
    result = qdrant.query_points(collection_name=settings.qdrant_collection, query=vector, limit=limit, query_filter=models.Filter(must=[models.FieldCondition(key="repo_url", match=models.MatchValue(value=repo_url))]), with_payload=True)
    return [{**point.payload, "score": point.score} for point in result.points if point.score >= 0.25]
