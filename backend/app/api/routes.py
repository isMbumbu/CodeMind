from fastapi import APIRouter, Depends, HTTPException
from openai import OpenAI
from pydantic import BaseModel, HttpUrl, Field
from sqlalchemy.orm import Session
from app.core.config import settings
from app.models.database import Repository, SessionLocal
from app.services.indexer import IndexingError, index_github, search_code

router = APIRouter()

def get_db():
    db = SessionLocal()
    try: yield db
    finally: db.close()

class IndexRequest(BaseModel): url: HttpUrl
class AskRequest(BaseModel): repo_url: HttpUrl; question: str = Field(min_length=3, max_length=2000)

@router.post("/repositories")
def create_repository(request: IndexRequest, db: Session = Depends(get_db)):
    url = str(request.url)
    try: result = index_github(url)
    except IndexingError as exc: raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc: raise HTTPException(status_code=502, detail="Indexing failed. Check service configuration and logs.") from exc
    repo = Repository(**result)
    db.add(repo); db.commit(); db.refresh(repo)
    return {"id": repo.id, **result, "status": repo.status}

@router.get("/repositories")
def list_repositories(db: Session = Depends(get_db)):
    return [{"id": r.id, "name": r.name, "source_url": r.source_url, "status": r.status, "indexed_at": r.indexed_at} for r in db.query(Repository).order_by(Repository.indexed_at.desc()).all()]

@router.post("/chat")
def ask(request: AskRequest):
    repo_url = str(request.repo_url)
    try: matches = search_code(repo_url, request.question)
    except Exception as exc: raise HTTPException(status_code=503, detail="Search is unavailable. Check embedding and Qdrant configuration.") from exc
    if not matches: return {"answer": "I couldn't find relevant code to answer that. Try a more specific question or index the repository first.", "citations": []}
    context = "\n\n".join(f"File: {m['path']} (lines {m['start_line']}-{m['end_line']})\n{m['text']}" for m in matches)
    if not settings.openai_api_key: raise HTTPException(status_code=503, detail="OPENAI_API_KEY is required to generate answers.")
    client = OpenAI(api_key=settings.openai_api_key)
    response = client.chat.completions.create(model=settings.chat_model, temperature=0, messages=[
        {"role":"system", "content":"Answer only from the supplied repository excerpts. If they do not support an answer, say so. Cite evidence inline as [path:line]. Never invent files, symbols, or behavior."},
        {"role":"user", "content":f"Question: {request.question}\n\nRepository excerpts:\n{context}"}
    ])
    return {"answer": response.choices[0].message.content or "", "citations": [{"path": m["path"], "start_line": m["start_line"], "end_line": m["end_line"], "score": m["score"], "snippet": m["text"]} for m in matches]}
