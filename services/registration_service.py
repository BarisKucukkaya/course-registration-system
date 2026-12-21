"""Use cases behind the registration functions. Each function maps to one workflow step."""

import json
from typing import Callable, Dict, List

from core.logging_utils import log_event

from models import domain as d
from models.request import parse_payload, raw_hash, salvage_registration_id
from services import rules

BlobWriter = Callable[[str, str], None]


def _meeting_to_json(m: d.Meeting) -> Dict[str, int]:
    return {"day": m.day, "start": m.start, "end": m.end}


def _enrolled_from_json(rows) -> List[d.EnrolledSection]:
    return [
        d.EnrolledSection(
            r["courseId"], r["sectionId"], int(r["credits"]), r.get("registrationId", ""),
            [d.Meeting(int(m["day"]), int(m["start"]), int(m["end"])) for m in r.get("meetings", [])],
        )
        for r in rows
    ]


def _enrolled_to_json(rows: List[d.EnrolledSection]):
    return [
        {"courseId": e.course_id, "sectionId": e.section_id, "credits": e.credits,
         "registrationId": e.registration_id, "meetings": [_meeting_to_json(m) for m in e.meetings]}
        for e in rows
    ]


# ---- 1. validate_request ------------------------------------------------------

def validate_request(repo, raw: bytes, blob_name: str) -> Dict[str, object]:
    payload, reason = parse_payload(raw)
    if payload is None:
        return _record_invalid(repo, raw, blob_name, d.INVALID_REQUEST, reason, salvage_registration_id(raw))

    if repo.get_semester_status(payload.semester) != "OPEN":
        return _record_invalid(
            repo, raw, blob_name, d.INVALID_REQUEST, "semester is not open", payload.registrationId,
            payload.studentId, payload.semester,
        )

    courses = [(c.courseId, c.sectionId) for c in payload.courses]
    result = repo.open_request(
        payload.registrationId, payload.studentId, payload.semester, payload.canonical_hash(),
        blob_name, courses,
    )
    if result.outcome == d.CONFLICT:
        return _record_invalid(
            repo, raw, blob_name, d.REGISTRATION_ID_CONFLICT,
            "registrationId already used with different content", None,
            payload.studentId, payload.semester,
        )
    if result.outcome in (d.DUPLICATE_COMPLETED, d.DUPLICATE_IN_PROGRESS):
        return {"outcome": result.outcome, "registrationId": payload.registrationId}

    items = repo.get_items(payload.registrationId)
    return {
        "outcome": "PROCEED",
        "registrationId": payload.registrationId,
        "studentId": payload.studentId,
        "semester": payload.semester,
        "attempt": result.attempt_count,
        "items": [{"itemNo": i.item_no, "courseId": i.course_id, "sectionId": i.section_id} for i in items],
    }


def _record_invalid(repo, raw, blob_name, code, reason, preferred_id, student_id=None, semester_id=None):
    """Store a rejected request. An id that is already taken falls back to INVALID-<hash>."""
    digest = raw_hash(raw)
    keys = [k for k in (preferred_id, f"INVALID-{digest[:16]}") if k]
    for key in keys:
        result = repo.open_request(
            key, student_id, semester_id, digest, blob_name, [], status=d.REJECTED, rejection_code=code,
        )
        if result.outcome == d.NEW:
            repo.set_notification_status(key, "NOT_REQUIRED")
            return {"outcome": "INVALID", "registrationId": key, "rejectionCode": code, "reason": reason}
        if result.outcome in (d.DUPLICATE_COMPLETED, d.DUPLICATE_IN_PROGRESS):
            return {"outcome": result.outcome, "registrationId": key}
    return {"outcome": "INVALID", "registrationId": keys[-1], "rejectionCode": code, "reason": reason}


# ---- 2-4. the three independent reads -----------------------------------------

def check_student(repo, student_id: str) -> Dict[str, object]:
    student = repo.get_student(student_id)
    code = rules.student_rejection(student)
    return {
        "eligible": code is None,
        "rejectionCode": code,
        "maxCredits": student.max_credits if student else None,
    }


def get_academic_history(repo, student_id: str) -> Dict[str, object]:
    return {"passedCourses": sorted(repo.get_passed_courses(student_id))}


def get_current_enrollments(repo, student_id: str, semester: str) -> Dict[str, object]:
    enrolled, credits = repo.get_enrollments(student_id, semester)
    return {"enrollments": _enrolled_to_json(enrolled), "registeredCredits": credits}


# ---- 5. evaluate_course -------------------------------------------------------

def evaluate_course(repo, body: Dict[str, object]) -> Dict[str, object]:
    registration_id = body["registrationId"]
    item_no = int(body["itemNo"])
    course_id, section_id, semester = body["courseId"], body["sectionId"], body["semester"]

    if "passedCourses" in body:
        passed = set(body["passedCourses"])
    else:
        passed = set(repo.get_passed_courses(body["studentId"]))
    if "enrollments" in body:
        enrolled = _enrolled_from_json(body["enrollments"])
    else:
        enrolled, _ = repo.get_enrollments(body["studentId"], semester)

    section = repo.get_section(course_id, section_id, semester)
    code = rules.evaluate_course(
        section, repo.get_prerequisites(course_id), passed, enrolled, registration_id, course_id
    )
    repo.save_evaluation(
        registration_id, item_no, "REJECTED" if code else "ELIGIBLE", code,
        section.credits if section else None,
    )
    return {"itemNo": item_no, "eligible": code is None, "rejectionCode": code}


# ---- 6. resolve_selection -----------------------------------------------------

def resolve_selection(repo, registration_id: str, student_id: str, semester: str) -> Dict[str, object]:
    items = repo.get_items(registration_id)
    student = repo.get_student(student_id)
    if student is None or rules.student_rejection(student):
        return {"candidates": [], "rejected": []}
    enrolled, registered = repo.get_enrollments(student_id, semester)
    sections = {
        i.item_no: repo.get_section(i.course_id, i.section_id, semester)
        for i in items
        if i.eval_status == "ELIGIBLE" and i.final_status != d.APPROVED
    }
    candidates, rejected = rules.select_candidates(items, sections, enrolled, registered, student.max_credits)
    for item_no, code in rejected.items():
        repo.reject_item(registration_id, item_no, code)
    return {
        "candidates": [{"itemNo": n} for n in candidates],
        "rejected": [{"itemNo": n, "rejectionCode": c} for n, c in sorted(rejected.items())],
    }


# ---- 7. commit_enrollment -----------------------------------------------------

def commit_enrollment(repo, registration_id: str, item_no: int, student_id: str, semester: str):
    item = next((i for i in repo.get_items(registration_id) if i.item_no == item_no), None)
    student = repo.get_student(student_id)
    result = repo.commit_course(
        registration_id, item_no, student_id, semester, item.course_id, item.section_id,
        item.credits or 0, student.max_credits,
    )
    return {
        "itemNo": item_no,
        "approved": result.approved,
        "rejectionCode": result.rejection_code,
        "alreadyDone": result.already_done,
    }


# ---- 8. finalize_request ------------------------------------------------------

def finalize_request(repo, registration_id: str, rejection_code=None) -> Dict[str, object]:
    outcome = repo.finalize(registration_id, rejection_code)
    return {"registrationId": registration_id, **outcome}


# ---- 9. send_notification -----------------------------------------------------

def send_notification(repo, writer: BlobWriter, registration_id: str) -> Dict[str, object]:
    summary = repo.get_request_summary(registration_id)
    name = f"{registration_id}.json"
    writer(name, _notification_text(summary))
    repo.set_notification_status(registration_id, "SENT")
    return {"notification": "SENT", "blob": name}


def _notification_text(summary) -> str:
    return json.dumps(
        {
            "to": summary.get("email"),
            "student": summary.get("studentName"),
            "registrationId": summary["registrationId"],
            "status": summary["status"],
            "rejectionCode": summary.get("rejectionCode"),
            "courses": summary["courses"],
        },
        indent=2,
    )


# ---- 10. record_failure -------------------------------------------------------

def record_failure(repo, writer: BlobWriter, registration_id: str, step: str, scope: str = "MAIN"):
    if scope == "NOTIFICATION":
        repo.set_notification_status(registration_id, "FAILED")
        return {"registrationId": registration_id, "recorded": "NOTIFICATION_FAILED"}

    changed = repo.mark_failed(registration_id, step)
    try:  # the student is told on a best effort basis
        summary = repo.get_request_summary(registration_id)
        if summary:
            writer(f"{registration_id}-failed.json", _notification_text(summary))
    except Exception as exc:  # noqa: BLE001
        log_event("failure_notice_not_written", registrationId=registration_id, error=str(exc))
    return {"registrationId": registration_id, "recorded": "FAILED" if changed else "UNCHANGED", "failedStep": step}
