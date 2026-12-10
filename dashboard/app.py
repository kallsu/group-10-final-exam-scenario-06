"""Standalone dashboard entry point; shared runtime wiring belongs to infrastructure."""
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from dashboard.monitoring import router
from dashboard.fixtures import fixture_readings

ROOT = Path(__file__).resolve().parent

def create_app(provider=None):
    app = FastAPI(title="S06 MacroController dashboard", docs_url=None, redoc_url=None)
    app.state.readings_provider = provider if provider is not None else fixture_readings
    app.state.templates = Jinja2Templates(directory=str(ROOT / "templates"))
    app.mount("/static", StaticFiles(directory=str(ROOT / "static")), name="static")
    app.include_router(router)

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/monitoring", status_code=303)

    return app

app = create_app()
