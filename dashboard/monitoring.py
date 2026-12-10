"""Monitoring foundation: presentation only, using the agreed processed type."""
from datetime import timezone
import re
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from s06_simulator.registry import DEVICES

router = APIRouter()
LABELS = {
    "room_temperature": "Room temperature",
    "room_humidity": "Room humidity",
    "motion_status": "Motion status",
    "electricity_consumption": "Electricity consumption",
}

def reading_view(reading):
    value = reading.value
    return {
        "label": LABELS[reading.sensor_field],
        "value": str(value).lower() if isinstance(value, bool) else format(value, ",f"),
        "unit": reading.unit,
        "metadata": (
            ("Device / site", reading.device_id),
            ("Event ID", reading.event_id),
            ("Run ID", reading.run_id),
            ("Observed at (UTC)", reading.observed_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")),
            ("Supplier", reading.supplier if reading.supplier is not None else "Not supplied"),
            ("Source ID", reading.source_id if reading.source_id is not None else "Not supplied"),
            ("Source status", reading.source_status if reading.source_status is not None else "Not supplied"),
        ),
        "status": reading.status,
    }

@router.get("/monitoring", response_class=HTMLResponse)
def monitoring(request: Request):
    params = request.query_params
    run_id = params.get('run_id', request.app.state.run_id)
    device_id = params.get('device_id', '')
    sensor_field = params.get('sensor_field', '')
    event_id = params.get('event_id', '')
    error, status, readings = None, 200, []
    if not re.fullmatch(r'[A-Za-z0-9-]{1,64}', run_id):
        error, status = 'Enter a run ID using 1–64 letters, digits or hyphens.', 400
    elif device_id and device_id not in DEVICES:
        error, status = 'Choose a registered device / site.', 400
    elif sensor_field and sensor_field not in LABELS:
        error, status = 'Choose a supported sensor field.', 400
    elif event_id and (not event_id.strip() or not event_id.isprintable()):
        error, status = 'Enter a printable event ID.', 400
    elif request.app.state.readings_store is None:
        error, status = 'Monitoring is unavailable: the read service is not connected. Retry after it is connected.', 503
    else:
        store = request.app.state.readings_store
        try:
            if event_id:
                item = store.get(run_id, event_id)
                items = [] if item is None else [item]
            else:
                items = store.list_readings(run_id, device_id=device_id or None,
                                            sensor_field=sensor_field or None, limit=100)
            items = [item for item in items if item.run_id == run_id
                     and (not device_id or item.device_id == device_id)
                     and (not sensor_field or item.sensor_field == sensor_field)
                     and (not event_id or item.event_id == event_id)]
            # Stable ordering preserves full datetime precision without converting
            # far-future microseconds to a rounded floating-point timestamp.
            items.sort(key=lambda item: item.event_id)
            items.sort(key=lambda item: item.observed_at, reverse=True)
            readings = [reading_view(item) for item in items[:100]]
        except Exception:
            # Boundary failures must not expose SQL, credentials or stale data.
            error, status = 'Readings could not be retrieved. Retry after the read service is restored.', 503
    return request.app.state.templates.TemplateResponse(
        request=request, name="monitoring.html",
        status_code=status,
        context={"readings": readings, "active_page": "monitoring", "title": "Monitoring",
                 "run_id": run_id, "device_id": device_id, "sensor_field": sensor_field,
                 "event_id": event_id, "fields": LABELS, "devices": DEVICES, "error": error},
    )
