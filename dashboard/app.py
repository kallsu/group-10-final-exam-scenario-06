"""Standalone dashboard entry point; shared runtime wiring belongs to infrastructure."""
from pathlib import Path
import os
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from dashboard.monitoring import router
from dashboard.sql_reader import PostgreSQLReader
from dashboard.control import router as control_router, ControlGateway

ROOT = Path(__file__).resolve().parent

def create_app(store=None, *, run_id=None, database_url=None, control_gateway=None):
    app = FastAPI(title="S06 MacroController dashboard", docs_url=None, redoc_url=None)
    url = database_url if database_url is not None else os.getenv('DATABASE_URL')
    app.state.readings_store = store if store is not None else (PostgreSQLReader(url) if url else None)
    app.state.run_id = run_id if run_id is not None else os.getenv('S06_RUN_ID', '')
    app.state.templates = Jinja2Templates(directory=str(ROOT / "templates"))
    app.mount("/static", StaticFiles(directory=str(ROOT / "static")), name="static")
    app.include_router(router)
    app.state.control_gateway = control_gateway if control_gateway is not None else ControlGateway(
        os.getenv("S06_CONTROL_API_URL"), os.getenv("S06_READ_API_URL"))
    app.include_router(control_router)

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/monitoring", status_code=303)

    return app

app = create_app()
