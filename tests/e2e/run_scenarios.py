"""Runs T1 to T13 against a SQL Server, calling the service layer in the same order as la-registration.

    set SQL_CONNECTION_STRING=...
    python tests/e2e/run_scenarios.py

The database is reset first. Retries and the failure handler are imitated here, so this checks the
data and the rules. Logic Apps and Event Grid are checked separately in Azure.
"""

import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
os.environ["ENABLE_FAULT_INJECTION"] = "true"

from core.db import connect  # noqa: E402
from core.errors import ServiceError, TransientError  # noqa: E402
from repositories.sql_repository import SqlRegistrationRepository  # noqa: E402
from services import registration_service as svc  # noqa: E402
from services import report_service  # noqa: E402

SAMPLES = ROOT / "samples" / "registrations"
MAX_RETRIES = 4
STEP_NAMES = {
    "validate_request": "ValidateRequest", "check_student": "CheckStudent",
    "get_academic_history": "GetAcademicHistory", "get_current_enrollments": "GetCurrentEnrollments",
    "evaluate_course": "EvaluateCourses", "resolve_selection": "ResolveSelection",
    "commit_enrollment": "CommitCourses", "finalize_request": "IsStudentEligible",
}

notifications = {}
reports = {}
results = []


def query(sql, params=()):
    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        rows = [tuple(r) for r in cur.fetchall()] if cur.description else None
        conn.commit()
        return rows
    finally:
        conn.close()


def call(function, registration_id, action, trace):
    retries = 0
    while True:
        try:
            value = action(SqlRegistrationRepository(function, registration_id))
            trace.append((function, retries))
            return value
        except TransientError as exc:
            retries += 1
            if retries > MAX_RETRIES:
                exc.function = function
                raise
        except ServiceError as exc:
            exc.function = function
            raise


def notify(registration_id):
    repo = SqlRegistrationRepository("send_notification", registration_id)
    svc.send_notification(repo, lambda name, text: notifications.__setitem__(name, text), registration_id)


def process(filename):
    raw = (SAMPLES / filename).read_bytes()
    trace = []
    registration_id = None
    try:
        started = call("validate_request", None, lambda r: svc.validate_request(r, raw, f"incoming/{filename}"), trace)
        registration_id = started["registrationId"]
        if started["outcome"] != "PROCEED":
            return {"outcome": started["outcome"], "code": started.get("rejectionCode"), "trace": trace}
        student, semester = started["studentId"], started["semester"]

        eligibility = call("check_student", registration_id, lambda r: svc.check_student(r, student), trace)
        history = call("get_academic_history", registration_id, lambda r: svc.get_academic_history(r, student), trace)
        current = call("get_current_enrollments", registration_id,
                       lambda r: svc.get_current_enrollments(r, student, semester), trace)

        if eligibility["eligible"]:
            for item in started["items"]:
                body = {
                    "registrationId": registration_id, "itemNo": item["itemNo"], "studentId": student,
                    "semester": semester, "courseId": item["courseId"], "sectionId": item["sectionId"],
                    "passedCourses": history["passedCourses"], "enrollments": current["enrollments"],
                }
                call("evaluate_course", registration_id, lambda r, b=body: svc.evaluate_course(r, b), trace)
            selection = call("resolve_selection", registration_id,
                             lambda r: svc.resolve_selection(r, registration_id, student, semester), trace)
            for candidate in selection["candidates"]:
                call("commit_enrollment", registration_id,
                     lambda r, n=candidate["itemNo"]: svc.commit_enrollment(r, registration_id, n, student, semester),
                     trace)
            final = call("finalize_request", registration_id,
                         lambda r: svc.finalize_request(r, registration_id), trace)
        else:
            final = call("finalize_request", registration_id,
                         lambda r: svc.finalize_request(r, registration_id, eligibility["rejectionCode"]), trace)
    except ServiceError as exc:
        step = STEP_NAMES.get(getattr(exc, "function", None), "unknown")
        svc.record_failure(SqlRegistrationRepository(None, None),
                           lambda name, text: notifications.__setitem__(name, text), registration_id, step, "MAIN")
        return {"outcome": "FAILED", "step": step, "error": exc.error_type, "trace": trace}
    notify(registration_id)
    return {"outcome": final["status"], "trace": trace}


def request_row(registration_id):
    return query("SELECT status, rejection_code, failed_step, attempt_count, duplicate_count, notification_status "
                 "FROM registration_requests WHERE registration_id = ?", (registration_id,))[0]


def items(registration_id):
    return {r[0]: (r[1], r[2]) for r in query(
        "SELECT course_id, final_status, rejection_code FROM registration_items "
        "WHERE registration_id = ? ORDER BY item_no", (registration_id,))}


def seats(course):
    return query("SELECT enrolled_count FROM course_sections WHERE course_id = ?", (course,))[0][0]


def record(test, description, passed, actual):
    results.append((test, description, passed, actual))
    print(f"{'PASS' if passed else 'FAIL'}  {test:4} {description}: {actual}")


def retries_of(outcome, function):
    return sum(r for f, r in outcome["trace"] if f == function)


def main():
    subprocess.run([sys.executable, str(ROOT / "scripts" / "init_db.py"), "--reset", "--fault-table"],
                   check=True, cwd=ROOT)

    out = process("reg-1001.json")
    row, got = request_row("REG-1001"), items("REG-1001")
    record("T1", "valid request approved", out["outcome"] == "APPROVED" and row[0] == "APPROVED", f"{row[0]}, {got}")
    enrolled = query("SELECT COUNT(*) FROM enrollments WHERE student_id = 'S1001'")[0][0]
    credits = query("SELECT registered_credits FROM student_semester_credits WHERE student_id = 'S1001'")[0][0]
    record("T12", "enrolments, capacity and credits updated",
           enrolled == 3 and seats("CENG102") == 1 and credits == 11 and "REG-1001.json" in notifications,
           f"{enrolled} enrolments, CENG102 enrolled_count={seats('CENG102')}, credits={credits}, notification written")

    out = process("reg-1003.json")
    row = request_row("REG-1003")
    record("T2", "suspended student rejected", row[:2] == ("REJECTED", "STUDENT_INELIGIBLE"), f"{row[:2]}")
    out = process("reg-invalid.json")
    row = request_row("REG-1099")
    record("T2", "invalid file rejected", row[:2] == ("REJECTED", "INVALID_REQUEST"), f"{row[:2]}")

    out = process("reg-1004.json")
    row = request_row("REG-1004")
    record("T3", "unpaid tuition rejected", row[:2] == ("REJECTED", "TUITION_UNPAID"), f"{row[:2]}")

    out = process("reg-1002.json")
    row, got = request_row("REG-1002"), items("REG-1002")
    record("T4", "missing prerequisite rejects only that course",
           row[0] == "PARTIALLY_APPROVED" and got["CENG305"] == ("REJECTED", "PREREQUISITE_NOT_MET")
           and got["CENG201"][0] == "APPROVED" and got["MATH102"][0] == "APPROVED", f"{row[0]}, {got}")

    process("reg-1006.json")
    got = items("REG-1006")
    total = query("SELECT registered_credits FROM student_semester_credits WHERE student_id = 'S1005'")[0][0]
    record("T8", "credit limit enforced",
           got["CENG399"] == ("REJECTED", "CREDIT_LIMIT_EXCEEDED") and total <= 12, f"{got}, credits={total} of 12")

    process("reg-1009.json")
    got = items("REG-1009")
    record("T5", "full section rejected", got["PHYS101"] == ("REJECTED", "CAPACITY_FULL"), f"{got}")
    process("reg-1007.json")
    process("reg-1008.json")
    first, second = request_row("REG-1007")[0], request_row("REG-1008")[0]
    record("T5", "last seat goes to one student", (first, second) == ("APPROVED", "REJECTED") and seats("CENG399") == 1,
           f"REG-1007={first}, REG-1008={second}, CENG399 enrolled_count={seats('CENG399')}")

    process("reg-1005.json")
    got = items("REG-1005")
    record("T7", "timetable conflict prevented",
           got["CENG210"][0] == "APPROVED" and got["ENGL101"] == ("REJECTED", "TIMETABLE_CONFLICT"), f"{got}")

    pending = query("SELECT COUNT(*) FROM registration_items WHERE eval_status = 'PENDING' "
                    "AND registration_id IN ('REG-1001', 'REG-1002', 'REG-1006')")[0][0]
    record("T6", "every requested course evaluated", pending == 0, f"{pending} items left pending")

    query("INSERT INTO fault_injection (registration_id, function_name, mode, remaining) "
          "VALUES ('REG-1010', 'evaluate_course', 'TRANSIENT_ONCE', 1)")
    out = process("reg-1010.json")
    record("T9", "temporary failure retried and recovered",
           out["outcome"] == "APPROVED" and retries_of(out, "evaluate_course") == 1,
           f"{out['outcome']}, evaluate_course retries={retries_of(out, 'evaluate_course')}")

    query("INSERT INTO fault_injection (registration_id, function_name, mode, remaining) "
          "VALUES ('REG-1011', 'evaluate_course', 'PERMANENT', 1)")
    out = process("reg-1011.json")
    row = request_row("REG-1011")
    record("T10", "permanent failure handled, no retry",
           out["outcome"] == "FAILED" and row[0] == "FAILED" and row[2] == "EvaluateCourses",
           f"status={row[0]}, failed_step={row[2]}, error={out.get('error')}")

    before = seats("CENG102")
    out = process("reg-1001.json")
    row = request_row("REG-1001")
    record("T11", "duplicate file ignored",
           out["outcome"] == "DUPLICATE_COMPLETED" and row[4] == 1 and seats("CENG102") == before,
           f"{out['outcome']}, duplicate_count={row[4]}, CENG102 enrolled_count={seats('CENG102')}")
    out = process("reg-1001-different-content.json")
    record("T11", "same id with different content rejected", out.get("code") == "REGISTRATION_ID_CONFLICT",
           f"{out['outcome']}, {out.get('code')}")

    scheduled = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:00Z")
    report = report_service.build_report(SqlRegistrationRepository("build_report"), scheduled)
    stored = report_service.store_report(SqlRegistrationRepository("store_report"),
                                         lambda name, text: reports.__setitem__(name, text), report)
    record("T13", "report built and stored",
           stored["blob"] in reports and report["totals"]["failed"] == 1 and "CENG399-A" in report["fullSections"]
           and not report["warnings"], f"{report['totals']}, full={report['fullSections']}, blob={stored['blob']}")

    failed = [r for r in results if not r[2]]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
