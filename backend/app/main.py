import logging
import uuid
from collections.abc import Awaitable, Callable

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.deps import request_limit
from app.api.routes import auth, changes, chat, code, files, github_app, health, meta, repositories
from app.core.config import get_settings
from app.core.logging import configure_logging, request_id_var
from app.core.providers import ConfigurationError
from app.core.security import SecurityMiddleware

logger = logging.getLogger(__name__)


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    docs = settings.docs_enabled
    app = FastAPI(
        title=settings.app_name,
        version="0.2.0",
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        # The session and visitor cookies travel with cross-origin requests from the frontend.
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )
    # Added last, so it runs first: size, origin and headers apply to every response, CORS included.
    app.add_middleware(
        SecurityMiddleware,
        allowed_origins=settings.allowed_origins,
        max_request_bytes=settings.max_request_bytes,
        hsts=settings.production,
    )

    @app.middleware("http")
    async def request_id_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        token = request_id_var.set(request_id)
        try:
            response = await call_next(request)
        except Exception:
            # Unhandled errors are logged here, where the request id is still in context.
            logger.exception("Unhandled error on %s %s", request.method, request.url.path)
            response = JSONResponse(
                status_code=500, content={"detail": "Internal server error.", "request_id": request_id}
            )
        finally:
            request_id_var.reset(token)
        response.headers["X-Request-ID"] = request_id
        return response

    @app.exception_handler(ConfigurationError)
    async def configuration_error(_: Request, exc: ConfigurationError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    app.include_router(health.router)
    limited = [Depends(request_limit)]  # every /api request, before any database work
    for module in (auth, repositories, chat, files, code, changes, github_app, meta):
        app.include_router(module.router, prefix="/api", dependencies=limited)
    return app


app = create_app()
