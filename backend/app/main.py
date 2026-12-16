import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .routers import auth, cases, governance, intake, ops

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

app = FastAPI(title="Safety Operations Hub API (local synthetic pilot)", docs_url="/api/docs",
              openapi_url="/api/openapi.json", redoc_url=None)

for r in (auth.router, intake.router, cases.router, ops.router, governance.router):
    app.include_router(r)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    # Never echo internals (which could include record content) to the client or logs.
    logging.getLogger("soh").error("unhandled error on %s %s: %s", request.method, request.url.path, type(exc).__name__)
    return JSONResponse({"detail": "Internal error; the action was not applied."}, status_code=500)


@app.get("/api/health")
def health():
    return {"status": "ok"}
