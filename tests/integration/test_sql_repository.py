"""Runs against a real SQL Server (local container or Azure SQL).

    set SQL_CONNECTION_STRING=...
    python scripts/init_db.py --reset --fault-table
    pytest tests/integration -m integration

Each test resets the sample data first.
"""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from core.db import connect
from models import domain as d
from repositories.sql_repository import SqlRegistrationRepository
from services import registration_service as svc
from tests.unit.test_flow import run

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("SQL_CONNECTION_STRING"), reason="SQL_CONNECTION_STRING not set"),
]

ROOT = Path(__file__).resolve().parent.parent.parent
SEM = "2026-FALL"


@pytest.fixture(autouse=True)
def fresh_data():
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "init_db.py"), "--reset", "--fault-table"],
        check=True, cwd=ROOT,
    )


def sql(query, params=()):
    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute(query, params)
        rows = cur.fetchall() if cur.description else None
        conn.commit()
        return rows
    finally:
        conn.close()


def go(registration_id, student, courses):
    return run(SqlRegistrationRepository(), registration_id, student, courses)


def test_approved_request_updates_counters_and_enrollments():
    result = go("T-1", "S1001", [("CENG102", "A"), ("MATH102", "A"), ("ENGL101", "A")])
    assert result["status"] == d.APPROVED
    assert sql("SELECT enrolled_count FROM course_sections WHERE course_id='CENG102'")[0][0] == 1
    assert sql("SELECT registered_credits FROM student_semester_credits WHERE student_id='S1001'")[0][0] == 11
    assert sql("SELECT COUNT(*) FROM enrollments WHERE student_id='S1001'")[0][0] == 3


def test_mixed_request_is_partially_approved():
    result = go("T-2", "S1002", [("CENG201", "A"), ("CENG305", "A"), ("MATH102", "A")])
    assert result["status"] == d.PARTIALLY_APPROVED
    rows = sql("SELECT course_id, final_status, rejection_code FROM registration_items "
               "WHERE registration_id='T-2' ORDER BY item_no")
    assert [tuple(r) for r in rows] == [
        ("CENG201", "APPROVED", None), ("CENG305", "REJECTED", "PREREQUISITE_NOT_MET"),
        ("MATH102", "APPROVED", None),
    ]


def test_same_file_twice_does_not_double_count():
    go("T-3", "S1001", [("CENG102", "A")])
    again = go("T-3", "S1001", [("CENG102", "A")])
    assert again["outcome"] == d.DUPLICATE_COMPLETED
    assert sql("SELECT enrolled_count FROM course_sections WHERE course_id='CENG102'")[0][0] == 1
    assert sql("SELECT duplicate_count FROM registration_requests WHERE registration_id='T-3'")[0][0] == 1


def test_two_students_race_for_the_last_seat():
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(go, "T-4a", "S1006", [("CENG399", "A")])
        second = pool.submit(go, "T-4b", "S1007", [("CENG399", "A")])
        statuses = sorted([first.result()["status"], second.result()["status"]])
    assert statuses == [d.APPROVED, d.REJECTED]
    assert sql("SELECT enrolled_count FROM course_sections WHERE course_id='CENG399'")[0][0] == 1
    assert sql("SELECT COUNT(*) FROM enrollments WHERE course_id='CENG399'")[0][0] == 1


def test_parallel_requests_of_one_student_cannot_exceed_the_credit_limit():
    # S1005 may hold 12 credits; the two requests together ask for 13
    jobs = [
        ("T-5a", 1, "CENG102", 4), ("T-5a", 2, "MATH102", 4), ("T-5a", 3, "ENGL101", 3),
        ("T-5b", 1, "CENG399", 2),
    ]
    repo = SqlRegistrationRepository()
    repo.open_request("T-5a", "S1005", SEM, "a" * 64, "x", [(c, "A") for r, n, c, _ in jobs if r == "T-5a"])
    repo.open_request("T-5b", "S1005", SEM, "b" * 64, "x", [("CENG399", "A")])

    def commit(job):
        rid, no, course, credits = job
        return SqlRegistrationRepository().commit_course(rid, no, "S1005", SEM, course, "A", credits, 12)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(commit, jobs))
    held = sql("SELECT registered_credits FROM student_semester_credits WHERE student_id='S1005'")[0][0]
    assert held <= 12
    assert held == sum(job[3] for job, result in zip(jobs, results) if result.approved)


def test_counters_match_enrollments_after_a_busy_run():
    for n, student in enumerate(("S1001", "S1002", "S1010", "S1011")):
        go(f"T-6-{n}", student, [("CENG102", "A")] if student != "S1002" else [("MATH102", "A")])
    rows = sql("SELECT s.enrolled_count, (SELECT COUNT(*) FROM enrollments e WHERE e.course_id=s.course_id "
               "AND e.section_id=s.section_id AND e.semester_id=s.semester_id) FROM course_sections s")
    assert all(r[0] == r[1] for r in rows)


def test_database_refuses_overbooking_even_without_the_application():
    with pytest.raises(Exception):
        sql("UPDATE course_sections SET enrolled_count = capacity + 1 WHERE course_id='CENG399'")


def test_transient_fault_is_raised_once_then_cleared(monkeypatch):
    from core.errors import TransientError

    monkeypatch.setenv("ENABLE_FAULT_INJECTION", "true")
    sql("INSERT INTO fault_injection VALUES ('T-7', 'check_student', 'TRANSIENT_ONCE', 1)")
    repo = SqlRegistrationRepository("check_student", "T-7")
    with pytest.raises(TransientError):
        repo.get_student("S1001")
    assert repo.get_student("S1001").student_id == "S1001"


def test_permanent_fault_keeps_failing(monkeypatch):
    from core.errors import PermanentError

    monkeypatch.setenv("ENABLE_FAULT_INJECTION", "true")
    sql("INSERT INTO fault_injection VALUES ('T-8', 'check_student', 'PERMANENT', 1)")
    repo = SqlRegistrationRepository("check_student", "T-8")
    for _ in range(3):
        with pytest.raises(PermanentError):
            repo.get_student("S1001")


def test_failed_request_can_be_uploaded_again():
    go("T-9", "S1001", [("CENG102", "A")])
    repo = SqlRegistrationRepository()
    sql("UPDATE registration_requests SET status='FAILED', failed_step='NotifyStudent' WHERE registration_id='T-9'")
    result = svc.validate_request(
        repo,
        b'{"registrationId":"T-9","studentId":"S1001","semester":"2026-FALL","courses":[{"courseId":"CENG102","sectionId":"A"}]}',
        "incoming/T-9.json",
    )
    assert result["outcome"] == "PROCEED" and result["attempt"] == 2
