"""Control presentation gateway; authorization and decisions remain in the API."""
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request as URLRequest, build_opener, HTTPRedirectHandler

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from s06_simulator.registry import DEVICES, GROUPS

router = APIRouter()
COMMANDS = ("cool", "stop cooling", "ventilate", "stop ventilation", "turn lights on",
            "turn lights off", "switch non-essential load off", "switch non-essential load on")
CONTROL_PATH = re.compile(
    r"/(?:groups/GROUP-01/(?:ticks(?:/[A-Za-z0-9-]{1,120}/finalize)?|commands(?:/[A-Za-z0-9-]{1,200})?)"
    r"|devices/SITE-0[12]/commands(?:/[A-Za-z0-9-]{1,200})?)\Z")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ControlGateway:
    """Bounded HTTP calls to fixed, server-configured services; never publish MQTT."""
    def __init__(self, control_url=None, read_url=None):
        self.control_url = self._url(control_url)
        self.read_url = self._url(read_url)

    @staticmethod
    def _url(value):
        if not value:
            return None
        parsed = urlsplit(value)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/")):
            raise ValueError("Control service URLs must be HTTP origins without credentials")
        return value.rstrip("/")

    def call(self, method, path, *, authorization=None, payload=None, params=None):
        reading = path == "/commands" and method == "GET" and params is not None
        base = self.read_url if reading else self.control_url
        if not base:
            return 503, {"error": "Control or history service is not configured."}
        prefix = "/api/v1/s06" if reading else "/api/v1/s06/control"
        url = base + prefix + path + ("?" + urlencode(params) if reading else "")
        headers = {"Accept": "application/json"}
        if authorization and not reading:
            headers["Authorization"] = authorization
        data = None if payload is None else json.dumps(payload, allow_nan=False).encode()
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = URLRequest(url, data=data, headers=headers, method=method)
        try:
            with build_opener(NoRedirect).open(request, timeout=5) as response:
                body = response.read(2_000_001)
                if len(body) > 2_000_000:
                    raise ValueError("Response too large")
                result = json.loads(body)
                if type(result) is not dict:
                    raise ValueError("Invalid service response")
                return response.status, result
        except HTTPError as error:
            # Do not relay exception text, upstream HTML or private diagnostics.
            messages = {400: "The service rejected the request inputs.",
                        401: "A valid demo credential is required.",
                        403: "Permission denied by the control service.",
                        404: "Command or decision window was not found.",
                        409: "Decision window is closed, missing or owned by another operator.",
                        422: "Check the request fields."}
            status = error.code if error.code in messages else 503
            error.close()
            return status, {"error": messages.get(status, "The service is temporarily unavailable.")}
        except TimeoutError:
            return 504, {"error": "Service request timed out. Inspect history before retrying a send."}
        except URLError as error:
            if isinstance(error.reason, TimeoutError):
                return 504, {"error": "Service request timed out. Inspect history before retrying a send."}
            return 503, {"error": "The service is temporarily unavailable."}
        except (OSError, ValueError):
            return 503, {"error": "The service is temporarily unavailable."}


@router.get("/control", response_class=HTMLResponse)
def control(request: Request):
    response = request.app.state.templates.TemplateResponse(
        request=request, name="control.html",
        context={"title": "Control", "active_page": "control", "devices": DEVICES,
                 "groups": GROUPS, "commands": COMMANDS, "run_id": request.app.state.run_id})
    response.headers["Cache-Control"] = "no-store"
    return response


@router.api_route("/control/api/{path:path}", methods=["GET", "POST"])
async def control_api(request: Request, path: str):
    from starlette.concurrency import run_in_threadpool

    path = "/" + path
    method = request.method
    history = path == "/history" and method == "GET"
    is_result = bool(re.fullmatch(r"/(groups/GROUP-01|devices/SITE-0[12])/commands/[A-Za-z0-9-]{1,200}", path))
    valid = history or (CONTROL_PATH.fullmatch(path) and
                        ((method == "GET" and is_result) or (method == "POST" and not is_result)))
    if not valid:
        return JSONResponse({"error": "Unsupported control request."}, status_code=400)
    params, payload = None, None
    if history:
        params = dict(request.query_params)
        allowed = {"run_id", "device_id", "command_event_id"}
        if (set(params) - allowed or not re.fullmatch(r"[A-Za-z0-9-]{1,64}", params.get("run_id", ""))
                or (params.get("device_id") and params["device_id"] not in DEVICES)
                or len(params.get("command_event_id", "")) > 200):
            return JSONResponse({"error": "Enter valid history filters."}, status_code=400)
        params = {key: value for key, value in params.items() if value}
        params["limit"] = 100
        path = "/commands"
    elif method == "POST" and not path.endswith("/finalize"):
        # Bound presentation requests. All semantic validation remains server-side.
        body = await request.body()
        try:
            if len(body) > 16384:
                raise ValueError()
            payload = json.loads(body)
            if type(payload) is not dict:
                raise ValueError()
            json.dumps(payload, allow_nan=False)
        except (ValueError, UnicodeError):
            return JSONResponse({"error": "Enter a valid control request."}, status_code=400)
    if len(request.headers.getlist("authorization")) > 1:
        return JSONResponse({"error": "Supply one demo credential."}, status_code=400)
    authorization = request.headers.get("authorization")
    if authorization and (len(authorization) > 512 or not authorization.isascii()
                          or any(ord(c) < 32 or ord(c) == 127 for c in authorization)):
        return JSONResponse({"error": "Enter a valid demo credential."}, status_code=400)
    status, result = await run_in_threadpool(
        request.app.state.control_gateway.call, method, path,
        authorization=authorization, payload=payload, params=params)
    return JSONResponse(result, status_code=status, headers={"Cache-Control": "no-store"})
