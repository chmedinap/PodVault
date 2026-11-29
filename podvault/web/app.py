"""FastAPI application entry point for the PodVault web interface."""

from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

from podvault.web.auth import AuthMiddleware
from podvault.web.login import router as login_router
from podvault.web.security import CSRFError, SecurityMiddleware, csrf_protect
from podvault.web.routes import router

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="PodVault", dependencies=[Depends(csrf_protect)])  # every route, see web/security.py
app.add_middleware(AuthMiddleware)
app.add_middleware(SecurityMiddleware)  # added last = runs first: headers also land on login redirects and 401s


@app.exception_handler(CSRFError)
async def csrf_refused(request: Request, exc: CSRFError):
    return PlainTextResponse(
        "This page is out of date (PodVault may have restarted) or the request came from another site. "
        "Go back, reload the page and try again.\n", status_code=403)


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.include_router(login_router)
app.include_router(router)


@app.get("/healthz", response_class=PlainTextResponse, include_in_schema=False)
def healthz():
    """Unauthenticated liveness check for Docker's HEALTHCHECK (see web/auth.py)."""
    return "ok"
