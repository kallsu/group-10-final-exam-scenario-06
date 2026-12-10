"""Monitoring foundation: presentation only, using the agreed processed type."""
from datetime import timezone
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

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
    readings = [reading_view(item) for item in request.app.state.readings_provider()]
    return request.app.state.templates.TemplateResponse(
        request=request, name="monitoring.html",
        context={"readings": readings, "active_page": "monitoring", "title": "Monitoring"},
    )
