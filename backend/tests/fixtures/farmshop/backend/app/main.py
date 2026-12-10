from fastapi import FastAPI

from app.api import farmers, orders

app = FastAPI(title="farmshop")
app.include_router(farmers.router)
app.include_router(orders.router, prefix="/api")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
