import logging
import re
import time

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.config import get_settings
from app.db import engine
from app.errors import AppError
from app.routes import (
    alerts,
    auth,
    bids,
    catalogue,
    documents,
    flow,
    gem,
    intake,
    price_sheets,
    pricing,
    reader,
    reports,
    requirements,
    settings,
    submissions,
    tenders,
    today,
    tracker,
    uploads,
)

log = logging.getLogger("api")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
_config = get_settings()
MAX_BODY = 1024 * 1024 * 1024  # a whole upload batch; single files have a lower limit
SAFE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": "frame-ancestors 'self'; base-uri 'none'; form-action 'none'; object-src 'none'",  # noqa: E501
}
MAX_JSON = 2 * 1024 * 1024
# The only addresses that take files. They check the login before they read the body; the others do not.
TAKES_FILES = re.compile(r"/(uploads|documents|import|versions|upload|acknowledgement|logo)$")

app = FastAPI(
    title="GeM Bid Management",
    docs_url=None if _config.is_production else "/api/docs",
    openapi_url=None if _config.is_production else "/api/openapi.json",
    redoc_url=None,
)
for module in (
    auth,
    alerts,
    requirements,
    catalogue,
    pricing,
    price_sheets,
    submissions,
    flow,
    bids,
    uploads,
    today,
    tenders,
    documents,
    gem,
    tracker,
    intake,
    reader,
    reports,
    settings,
):
    app.include_router(module.router)


@app.middleware("http")
async def protect(request: Request, call_next):
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        # Browsers do not let another site send this header without permission, which blocks CSRF.
        if request.headers.get("x-requested-with") != "gem-bids":
            return JSONResponse({"detail": "Missing X-Requested-With header."}, 403)
        length = request.headers.get("content-length")
        is_form = request.method == "POST" and TAKES_FILES.search(request.url.path)
        many = request.url.path in ("/api/uploads", "/api/documents")
        one_file = (_config.max_upload_mb + 1) * 1024 * 1024
        limit = MAX_JSON if not is_form else MAX_BODY if many else one_file
        if length is None and request.headers.get("transfer-encoding"):
            return JSONResponse({"detail": "Content-Length is required."}, 411)
        if length and int(length) > limit:
            return JSONResponse({"detail": "The upload is too large. Send fewer files at a time."}, 413)
    start = time.perf_counter()
    response = await call_next(request)
    response.headers["Server-Timing"] = f"app;dur={(time.perf_counter() - start) * 1000:.1f}"
    for name, value in SAFE_HEADERS.items():
        response.headers[name] = value
    response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(AppError)
async def app_error(_: Request, exc: AppError) -> JSONResponse:
    return JSONResponse({"detail": exc.message}, exc.status_code)


@app.exception_handler(RequestValidationError)
async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Leave out the submitted values: they can include passwords.
    fields = [{"field": ".".join(map(str, e["loc"][1:])), "message": e["msg"]} for e in exc.errors()]
    summary = "; ".join(f"{f['field']}: {f['message']}" if f["field"] else f["message"] for f in fields)
    return JSONResponse({"detail": summary, "fields": fields}, 422)


@app.get("/api/health")
def health() -> dict[str, str]:
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    return {"status": "ok"}
