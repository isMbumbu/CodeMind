from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    app_name: str = "CodeMind API"
    database_url: str = "postgresql+psycopg://codemind:codemind@localhost:5432/codemind"
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "code_chunks"
    openai_api_key: str = ""
    embedding_model: str = "text-embedding-3-small"
    chat_model: str = "gpt-4o-mini"
    chunk_size: int = 100
    chunk_overlap: int = 15
    max_file_bytes: int = 1_000_000
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
