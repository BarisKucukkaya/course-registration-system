import json
from datetime import datetime, timezone

import pytest

from core.db import is_transient, translate_db_error
from core.errors import PermanentError, TransientError
from models import domain as d
from models.request import parse_payload
from services import report_service
from services.rules import meetings_conflict, request_verdict
from tests.fakes import InMemoryRepository
from tests.unit.test_flow import repo, run  # noqa: F401  (fixture reuse)

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
SCHEDULED = "2026-12-17T12:00:00Z"


def test_meeting_overlap_rules():
    a = d.Meeting(1, 540, 660)
    assert a.overlaps(d.Meeting(1, 600, 720))
    assert not a.overlaps(d.Meeting(1, 660, 720))  # back to back
    assert not a.overlaps(d.Meeting(2, 540, 660))  # other day
    assert meetings_conflict([a], [d.Meeting(1, 0, 541)])


def test_request_verdict():
    assert request_verdict(2, 0) == d.APPROVED
    assert request_verdict(1, 1) == d.PARTIALLY_APPROVED
    assert request_verdict(0, 3) == d.REJECTED


@pytest.mark.parametrize("raw", [
    b"", b"[]", b"{}",
    b'{"registrationId":"R1","studentId":"S1","semester":"2026-FALL","courses":[]}',
    b'{"registrationId":"R 1","studentId":"S1","semester":"2026-FALL","courses":[{"courseId":"CENG101","sectionId":"A"}]}',
    b'{"registrationId":"R1","studentId":"S1","semester":"FALL-2026","courses":[{"courseId":"CENG101","sectionId":"A"}]}',
])
def test_invalid_payloads(raw):
    payload, reason = parse_payload(raw)
    assert payload is None and reason


def test_extra_fields_are_ignored_and_hash_ignores_layout():
    one = b'{"registrationId":"R1","studentId":"S1","semester":"2026-FALL","note":"x","courses":[{"courseId":"CENG101","sectionId":"A"}]}'
    two = b'{ "courses":[{"sectionId":"A","courseId":"CENG101"}], "semester":"2026-FALL","studentId":"S1","registrationId":"R1" }'
    assert parse_payload(one)[0].canonical_hash() == parse_payload(two)[0].canonical_hash()


def test_too_many_courses_and_large_files():
    many = ",".join('{"courseId":"CENG101","sectionId":"A"}' for _ in range(11))
    raw = ('{"registrationId":"R1","studentId":"S1","semester":"2026-FALL","courses":[%s]}' % many).encode()
    assert parse_payload(raw)[0] is None
    assert parse_payload(b" " * (64 * 1024 + 1))[0] is None


def test_report_with_no_requests():
    report = report_service.build_report(InMemoryRepository(), SCHEDULED, NOW)
    assert report["note"] == "NO_REQUESTS_IN_PERIOD"
    assert report["totals"]["processed"] == 0 and report["sections"] == []


def test_report_figures(repo):  # noqa: F811
    run(repo, "A1", "S1", [("SEM399", "A")])
    run(repo, "A2", "S2", [("SEM399", "A")])  # section already full
    run(repo, "A3", "S1", [("CENG102", "A"), ("CENG201", "A")])
    report = report_service.build_report(repo, SCHEDULED, NOW)
    assert report["totals"] == {
        "processed": 3, "approved": 1, "rejected": 1, "partiallyApproved": 1, "failed": 0, "inProgress": 0,
    }
    assert report["note"] is None and report["warnings"] == []
    seminar = next(s for s in report["sections"] if s["courseId"] == "SEM399")
    assert seminar["occupancyPercent"] == 100.0 and seminar["remainingCapacity"] == 0
    assert report["fullSections"] == ["SEM399-A"]
    assert report["generatedAt"] == "2026-12-17T12:00:00Z" and report["semester"] == "2026-FALL"


def test_report_flags_counter_drift(repo):  # noqa: F811
    run(repo, "B1", "S1", [("CENG102", "A")])
    repo.sections[("CENG102", "A")].enrolled_count += 1  # simulate a wrong counter
    report = report_service.build_report(repo, SCHEDULED, NOW)
    assert report["warnings"] and "CENG102-A" in report["warnings"][0]


def test_report_blob_name_comes_from_the_schedule_and_is_stable(repo):  # noqa: F811
    report = report_service.build_report(repo, SCHEDULED, NOW)
    written = []
    first = report_service.store_report(repo, lambda n, t: written.append(n), report)
    second = report_service.store_report(repo, lambda n, t: written.append(n), report)
    assert first == second == {"blob": "2026-FALL/report-2026-12-17T12-00-00Z.json"}
    assert repo.reports == [first["blob"]]


def test_error_classification():
    assert is_transient(Exception("Msg 40613, Level 20: Database is not currently available"))
    assert is_transient(Exception("Transaction was deadlocked (1205)"))
    assert not is_transient(Exception("Msg 208, Level 16: Invalid object name"))
    assert isinstance(translate_db_error(Exception("Msg 40613"), "x"), TransientError)
    assert isinstance(translate_db_error(Exception("Msg 208"), "x"), PermanentError)
    assert TransientError.http_status == 503 and PermanentError.http_status == 424


def test_example_request_from_the_assignment_is_accepted():
    raw = json.dumps({
        "registrationId": "REG-1001", "studentId": "STU-101", "semester": "2026-FALL",
        "courses": [{"courseId": "SE4458", "sectionId": "01"}, {"courseId": "SE3355", "sectionId": "02"},
                    {"courseId": "SE4402", "sectionId": "01"}],
    }).encode()
    payload, reason = parse_payload(raw)
    assert reason is None
    assert [c.courseId for c in payload.courses] == ["SE4458", "SE3355", "SE4402"]
