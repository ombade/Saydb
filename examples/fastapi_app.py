"""A small HTTP service in front of dbsay.

    pip install "dbsay" fastapi uvicorn
    uvicorn examples.fastapi_app:app

    curl -X POST localhost:8000/ask -H 'content-type: application/json' \\
         -d '{"question": "How many films are in each category?"}'

Write proposals are returned but there is no approval endpoint: an approval has to come from
the person who saw the preview, which needs sign-in and is out of scope for an example.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from dbsay import DbSay, DbSayError
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel


class Question(BaseModel):
    question: str
    conversation_id: str | None = None


def create_app(connect: Callable[[], DbSay] = DbSay.connect) -> FastAPI:
    """Build the app. `connect` is called once at startup; tests pass their own."""
    clients: dict[str, DbSay] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        db = connect()
        db.ingest()
        clients["db"] = db
        yield
        db.close()

    app = FastAPI(title="dbsay example", lifespan=lifespan)

    # Plain `def` handlers: dbsay is synchronous, and FastAPI runs these in a thread pool.
    @app.post("/ask")
    def ask(body: Question) -> dict[str, Any]:
        try:
            result = clients["db"].ask(body.question, conversation_id=body.conversation_id)
        except DbSayError as error:
            raise HTTPException(
                status_code=422, detail={"code": error.code, "message": error.message}
            ) from error
        return result.model_dump(mode="json")

    @app.get("/healthz")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
