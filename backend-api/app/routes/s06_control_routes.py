"""Authenticated entry points for single-device and group S06 control."""
from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from app.services.s06_control_service import S06ControlError


class S06ControlRoutes:
    def __init__(self, service):
        self.service = service
        self.router = APIRouter(prefix="/api/v1/s06/control")
        self.router.add_api_route("/groups/{group_id}/commands", self.command_group,
                                  methods=["POST"], status_code=202)
        self.router.add_api_route("/devices/{device_id}/commands", self.command_device,
                                  methods=["POST"], status_code=202)
        self.router.add_api_route("/groups/{group_id}/ticks/{tick_id}/finalize", self.finalize_tick,
                                  methods=["POST"], status_code=202)
        self.router.add_api_route("/groups/{group_id}/ticks", self.automation_tick,
                                  methods=["POST"], status_code=202)
        self.router.add_api_route("/groups/{group_id}/commands/{command_event_id}", self.group_result,
                                  methods=["GET"])
        self.router.add_api_route("/devices/{device_id}/commands/{command_event_id}", self.device_result,
                                  methods=["GET"])

    @staticmethod
    def _error(error):
        headers = {"WWW-Authenticate": "Bearer"} if error.status == 401 else None
        return JSONResponse(status_code=error.status,
                            content={"error": {"code": error.code, "message": error.message}},
                            headers=headers or {},
                            media_type="application/json",
                            background=None,
                            )

    def _call(self, operation, success_status=200):
        try:
            result = operation()
            return JSONResponse(status_code=success_status, content=result,
                                headers={"Cache-Control": "no-store"})
        except S06ControlError as error:
            response = self._error(error)
            response.headers["Cache-Control"] = "no-store"
            return response
        except Exception:
            return JSONResponse(status_code=503,
                                content={"error": {"code": "service_unavailable",
                                                   "message": "S06 control is temporarily unavailable."}},
                                headers={"Cache-Control": "no-store"})

    def command_group(self, group_id: str, request: Request, payload: object = Body(...)):
        return self._call(lambda: self.service.command_group(
            request.headers.getlist("authorization"), group_id, payload), success_status=202)

    def command_device(self, device_id: str, request: Request, payload: object = Body(...)):
        return self._call(lambda: self.service.command_device(
            request.headers.getlist("authorization"), device_id, payload), success_status=202)

    def finalize_tick(self, group_id: str, tick_id: str, request: Request):
        return self._call(lambda: self.service.finalize_tick(
            request.headers.getlist("authorization"), group_id, tick_id), success_status=202)

    def automation_tick(self, group_id: str, request: Request, payload: object = Body(...)):
        return self._call(lambda: self.service.run_automation_tick(
            request.headers.getlist("authorization"), group_id, payload), success_status=202)

    def group_result(self, group_id: str, command_event_id: str, request: Request):
        return self._call(lambda: self.service.group_result(
            request.headers.getlist("authorization"), group_id, command_event_id))

    def device_result(self, device_id: str, command_event_id: str, request: Request):
        return self._call(lambda: self.service.device_result(
            request.headers.getlist("authorization"), device_id, command_event_id))
