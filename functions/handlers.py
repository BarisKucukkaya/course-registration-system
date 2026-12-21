"""HTTP entry points for the Logic Apps. Each function only reads the request,
calls a service and turns the result or the error into an HTTP response."""

import json
import re

import azure.functions as func

from core.errors import PermanentError, ServiceError
from core.logging_utils import log_event
from models.request import parse_payload, salvage_registration_id
from repositories import blob_store
from repositories.sql_repository import SqlRegistrationRepository
from services import registration_service as registration
from services import report_service

bp = func.Blueprint()


def _route(name):
    return bp.route(route=name, methods=["POST"], auth_level=func.AuthLevel.FUNCTION)

_SUBJECT = re.compile(r"/containers/(?P<container>[^/]+)/blobs/(?P<blob>.+)$")


def _repo(function_name, registration_id=None):
    return SqlRegistrationRepository(function_name, registration_id)


def _respond(function_name, request, work):
    try:
        body = request.get_json()
    except ValueError:
        return _json({"errorType": "PERMANENT", "message": "request body is not valid JSON"}, 400)
    registration_id = body.get("registrationId") if isinstance(body, dict) else None
    try:
        result = work(body)
        log_event("function_ok", function=function_name, registrationId=registration_id)
        return _json(result, 200)
    except ServiceError as exc:
        log_event("function_error", function=function_name, registrationId=registration_id,
                  errorType=exc.error_type, step=exc.step or function_name, message=exc.message)
        return _json({"errorType": exc.error_type, "step": exc.step or function_name,
                      "message": exc.message}, exc.http_status)
    except Exception as exc:  # noqa: BLE001  - an unexpected bug is not worth retrying
        log_event("function_error", function=function_name, registrationId=registration_id,
                  errorType="PERMANENT", step=function_name, message=str(exc))
        return _json({"errorType": "PERMANENT", "step": function_name, "message": str(exc)},
                     PermanentError.http_status)


def _json(payload, status):
    return func.HttpResponse(json.dumps(payload, default=str), status_code=status, mimetype="application/json")


# ---- registration workflow ----------------------------------------------------

@_route("validate_request")
def validate_request(req: func.HttpRequest) -> func.HttpResponse:
    def work(body):
        match = _SUBJECT.search(body.get("subject", ""))
        if not match:
            raise PermanentError("event subject does not name a blob", "validate_request")
        container, blob = match.group("container"), match.group("blob")
        raw = blob_store.read_blob(container, blob)
        payload, _ = parse_payload(raw)
        registration_id = payload.registrationId if payload else salvage_registration_id(raw)
        return registration.validate_request(_repo("validate_request", registration_id), raw, f"{container}/{blob}")

    return _respond("validate_request", req, work)


@_route("check_student")
def check_student(req: func.HttpRequest) -> func.HttpResponse:
    return _respond("check_student", req, lambda b: registration.check_student(
        _repo("check_student", b.get("registrationId")), b["studentId"]))


@_route("get_academic_history")
def get_academic_history(req: func.HttpRequest) -> func.HttpResponse:
    return _respond("get_academic_history", req, lambda b: registration.get_academic_history(
        _repo("get_academic_history", b.get("registrationId")), b["studentId"]))


@_route("get_current_enrollments")
def get_current_enrollments(req: func.HttpRequest) -> func.HttpResponse:
    return _respond("get_current_enrollments", req, lambda b: registration.get_current_enrollments(
        _repo("get_current_enrollments", b.get("registrationId")), b["studentId"], b["semester"]))


@_route("evaluate_course")
def evaluate_course(req: func.HttpRequest) -> func.HttpResponse:
    return _respond("evaluate_course", req, lambda b: registration.evaluate_course(
        _repo("evaluate_course", b["registrationId"]), b))


@_route("resolve_selection")
def resolve_selection(req: func.HttpRequest) -> func.HttpResponse:
    return _respond("resolve_selection", req, lambda b: registration.resolve_selection(
        _repo("resolve_selection", b["registrationId"]), b["registrationId"], b["studentId"], b["semester"]))


@_route("commit_enrollment")
def commit_enrollment(req: func.HttpRequest) -> func.HttpResponse:
    return _respond("commit_enrollment", req, lambda b: registration.commit_enrollment(
        _repo("commit_enrollment", b["registrationId"]), b["registrationId"], int(b["itemNo"]),
        b["studentId"], b["semester"]))


@_route("finalize_request")
def finalize_request(req: func.HttpRequest) -> func.HttpResponse:
    return _respond("finalize_request", req, lambda b: registration.finalize_request(
        _repo("finalize_request", b["registrationId"]), b["registrationId"], b.get("rejectionCode")))


@_route("send_notification")
def send_notification(req: func.HttpRequest) -> func.HttpResponse:
    return _respond("send_notification", req, lambda b: registration.send_notification(
        _repo("send_notification", b["registrationId"]), blob_store.make_writer("notifications"),
        b["registrationId"]))


@_route("record_failure")
def record_failure(req: func.HttpRequest) -> func.HttpResponse:
    # not wired to fault injection: the failure handler must keep working while a fault is active
    return _respond("record_failure", req, lambda b: registration.record_failure(
        _repo(None, None), blob_store.make_writer("notifications"), b["registrationId"],
        b.get("step", "unknown"), b.get("scope", "MAIN")))


# ---- report workflow -----------------------------------------------------------

@_route("build_report")
def build_report(req: func.HttpRequest) -> func.HttpResponse:
    return _respond("build_report", req, lambda b: report_service.build_report(
        _repo("build_report"), b["scheduledTime"]))


@_route("store_report")
def store_report(req: func.HttpRequest) -> func.HttpResponse:
    return _respond("store_report", req, lambda b: report_service.store_report(
        _repo("store_report"), blob_store.make_writer("reports"), b["report"]))
