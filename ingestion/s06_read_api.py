"""Read-only PR 08 JSON API. No controller dispatch or dashboard presentation."""
from dataclasses import asdict
import os

from fastapi import FastAPI, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from ingestion.s06_read_store import ControlReadAdapter, MonitoringReadAdapter
from s06_simulator.registry import SENSOR_UNITS


def create_app(*, database_url=None, monitoring=None, control=None):
    app = FastAPI(title='S06 read service', docs_url='/api/doc', redoc_url=None)
    url = database_url if database_url is not None else os.getenv('DATABASE_URL')
    app.state.monitoring = monitoring if monitoring is not None else (MonitoringReadAdapter(url) if url else None)
    app.state.control = control if control is not None else (ControlReadAdapter(url) if url else None)

    def read(store, operation):
        if store is None:
            return JSONResponse({'error': 'Read service unavailable'}, status_code=503,
                                headers={'Cache-Control': 'no-store'})
        try:
            return JSONResponse(jsonable_encoder(operation(store)), headers={'Cache-Control': 'no-store'})
        except ValueError:
            return JSONResponse({'error': 'Invalid read request'}, status_code=400,
                                headers={'Cache-Control': 'no-store'})
        except Exception:
            # No SQL, DSN, credentials, supplied fragments or stale result data.
            return JSONResponse({'error': 'Read service unavailable'}, status_code=503,
                                headers={'Cache-Control': 'no-store'})

    @app.get('/api/v1/s06/readings')
    def readings(run_id: str, device_id: str | None = None, sensor_field: str | None = None,
                 event_id: str | None = None, limit: int = Query(100, ge=1, le=100)):
        def operation(store):
            # Validate filters even when looking up an individual event.
            ControlReadAdapter._scope(run_id, device_id, limit=limit)
            if sensor_field is not None and sensor_field not in SENSOR_UNITS:
                raise ValueError('Unknown sensor field')
            if event_id is not None:
                item = store.get(run_id, event_id)
                items = [] if item is None else [item]
                items = [item for item in items if (device_id is None or item.device_id == device_id)
                         and (sensor_field is None or item.sensor_field == sensor_field)]
            else:
                items = store.list_readings(run_id, device_id=device_id, sensor_field=sensor_field, limit=limit)
            # Decimal values stay exact JSON strings rather than rounded floats.
            return {'readings': [{**asdict(item), 'numeric_value':
                    str(item.numeric_value) if item.numeric_value is not None else None} for item in items]}
        return read(app.state.monitoring, operation)

    @app.get('/api/v1/s06/reports')
    def reports(run_id: str, device_id: str | None = None, command_event_id: str | None = None,
                limit: int = Query(100, ge=1, le=100)):
        return read(app.state.control, lambda store: {'reports': store.reports(
            run_id, device_id=device_id, command_event_id=command_event_id, limit=limit)})

    @app.get('/api/v1/s06/commands')
    def commands(run_id: str, device_id: str | None = None, command_event_id: str | None = None,
                 limit: int = Query(100, ge=1, le=100)):
        return read(app.state.control, lambda store: {'commands': store.command_history(
            run_id, device_id=device_id, command_event_id=command_event_id, limit=limit)})

    @app.get('/api/v1/s06/devices/{device_id}/state')
    def state(device_id: str, run_id: str):
        return read(app.state.control, lambda store: store.device_state(run_id, device_id))

    return app


app = create_app()
