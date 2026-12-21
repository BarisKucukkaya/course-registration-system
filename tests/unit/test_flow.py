import json

import pytest

from models import domain as d
from services import registration_service as svc
from tests.fakes import InMemoryRepository

MON_9_11 = (1, 540, 660)
MON_10_12 = (1, 600, 720)
MON_11_13 = (1, 660, 780)  # starts when MON_9_11 ends
TUE_9_11 = (2, 540, 660)


@pytest.fixture
def repo():
    r = InMemoryRepository()
    for sid in ("S1", "S2", "S3"):
        r.add_student(sid)
    r.add_student("SUSP", status="SUSPENDED")
    r.add_student("UNPAID", paid=False)
    r.add_student("SMALL", max_credits=7)
    for cid, credits, prereqs in [
        ("CENG101", 4, []), ("CENG102", 4, ["CENG101"]), ("CENG201", 4, ["CENG102"]),
        ("MATH101", 4, []), ("ENGL101", 3, []), ("SEM399", 2, []),
    ]:
        r.add_course(cid, credits, prereqs)
    r.add_section("CENG101", "A", 40, [TUE_9_11])
    r.add_section("CENG102", "A", 30, [MON_9_11])
    r.add_section("CENG201", "A", 30, [MON_10_12])
    r.add_section("MATH101", "A", 30, [MON_11_13])
    r.add_section("ENGL101", "A", 30, [(3, 540, 720)])
    r.add_section("SEM399", "A", 1, [(5, 780, 900)])
    r.passed["S1"] = ["CENG101"]
    r.passed["SMALL"] = ["CENG101"]
    return r


def run(repo, registration_id, student, courses, semester="2026-FALL"):
    """Drive the same steps the workflow runs, in the same order."""
    payload = {
        "registrationId": registration_id, "studentId": student, "semester": semester,
        "courses": [{"courseId": c, "sectionId": s} for c, s in courses],
    }
    started = svc.validate_request(repo, json.dumps(payload).encode(), f"incoming/{registration_id}.json")
    if started["outcome"] != "PROCEED":
        return started
    eligibility = svc.check_student(repo, student)
    if not eligibility["eligible"]:
        return svc.finalize_request(repo, registration_id, eligibility["rejectionCode"])
    history = svc.get_academic_history(repo, student)
    current = svc.get_current_enrollments(repo, student, semester)
    for item in started["items"]:
        svc.evaluate_course(repo, {
            "registrationId": registration_id, "itemNo": item["itemNo"], "studentId": student,
            "semester": semester, "courseId": item["courseId"], "sectionId": item["sectionId"],
            "passedCourses": history["passedCourses"], "enrollments": current["enrollments"],
        })
    selection = svc.resolve_selection(repo, registration_id, student, semester)
    for candidate in selection["candidates"]:
        svc.commit_enrollment(repo, registration_id, candidate["itemNo"], student, semester)
    return svc.finalize_request(repo, registration_id)


def codes(repo, registration_id):
    return {i.course_id: (i.final_status, i.rejection_code) for i in repo.items[registration_id]}


def test_all_courses_approved(repo):
    result = run(repo, "R1", "S1", [("CENG102", "A"), ("ENGL101", "A")])
    assert result["status"] == d.APPROVED
    assert repo.sections[("CENG102", "A")].enrolled_count == 1
    assert repo.credit_rows[("S1", "2026-FALL")] == 7


def test_missing_prerequisite_rejects_only_that_course(repo):
    result = run(repo, "R2", "S1", [("CENG201", "A"), ("ENGL101", "A")])
    assert result["status"] == d.PARTIALLY_APPROVED
    assert codes(repo, "R2")["CENG201"] == (d.REJECTED, d.PREREQUISITE_NOT_MET)
    assert repo.sections[("CENG201", "A")].enrolled_count == 0


def test_nothing_approved_is_rejected(repo):
    result = run(repo, "R3", "S2", [("CENG102", "A")])  # S2 has no history
    assert result["status"] == d.REJECTED


@pytest.mark.parametrize("student,code", [
    ("SUSP", d.STUDENT_INELIGIBLE), ("UNPAID", d.TUITION_UNPAID), ("GHOST", d.STUDENT_NOT_FOUND),
])
def test_student_level_failures_reject_whole_request(repo, student, code):
    result = run(repo, f"R-{student}", student, [("ENGL101", "A"), ("MATH101", "A")])
    assert result["status"] == d.REJECTED
    assert repo.requests[f"R-{student}"]["code"] == code
    assert all(v == (d.REJECTED, code) for v in codes(repo, f"R-{student}").values())
    assert repo.sections[("ENGL101", "A")].enrolled_count == 0


def test_timetable_conflict_keeps_the_course_requested_first(repo):
    repo.add_course("PHYS101", 3)
    repo.add_section("PHYS101", "A", 30, [MON_10_12])
    result = run(repo, "R4", "S1", [("CENG102", "A"), ("PHYS101", "A")])  # Mon 9-11 vs Mon 10-12
    assert result["status"] == d.PARTIALLY_APPROVED
    assert codes(repo, "R4")["CENG102"][0] == d.APPROVED
    assert codes(repo, "R4")["PHYS101"] == (d.REJECTED, d.TIMETABLE_CONFLICT)


def test_back_to_back_classes_do_not_conflict(repo):
    result = run(repo, "R5", "S1", [("CENG102", "A"), ("MATH101", "A")])  # 9-11 then 11-13
    assert result["status"] == d.APPROVED


def test_conflict_with_existing_enrollment(repo):
    run(repo, "R6a", "S1", [("CENG102", "A")])
    repo.passed["S1"] = ["CENG101", "CENG102"]
    result = run(repo, "R6b", "S1", [("CENG201", "A")])
    assert result["status"] == d.REJECTED
    assert codes(repo, "R6b")["CENG201"][1] == d.TIMETABLE_CONFLICT


def test_credit_limit_is_greedy_in_request_order(repo):
    # limit 7: CENG102 (4) fits, MATH101 (4) would make 8, ENGL101 (3) fits again
    result = run(repo, "R7", "SMALL", [("CENG102", "A"), ("MATH101", "A"), ("ENGL101", "A")])
    assert result["status"] == d.PARTIALLY_APPROVED
    assert codes(repo, "R7")["MATH101"] == (d.REJECTED, d.CREDIT_LIMIT_EXCEEDED)
    assert codes(repo, "R7")["ENGL101"][0] == d.APPROVED
    assert repo.credit_rows[("SMALL", "2026-FALL")] == 7


def test_full_section_is_rejected_and_uses_no_capacity(repo):
    run(repo, "R8a", "S1", [("SEM399", "A")])
    result = run(repo, "R8b", "S2", [("SEM399", "A")])
    assert result["status"] == d.REJECTED
    assert codes(repo, "R8b")["SEM399"] == (d.REJECTED, d.CAPACITY_FULL)
    assert repo.sections[("SEM399", "A")].enrolled_count == 1
    assert repo.credit_rows.get(("S2", "2026-FALL"), 0) == 0


def test_section_filled_between_evaluation_and_commit(repo):
    payload = {"registrationId": "R9", "studentId": "S2", "semester": "2026-FALL",
               "courses": [{"courseId": "SEM399", "sectionId": "A"}]}
    svc.validate_request(repo, json.dumps(payload).encode(), "incoming/R9.json")
    svc.evaluate_course(repo, {"registrationId": "R9", "itemNo": 1, "studentId": "S2",
                               "semester": "2026-FALL", "courseId": "SEM399", "sectionId": "A"})
    assert repo.items["R9"][0].eval_status == "ELIGIBLE"
    run(repo, "R9-other", "S1", [("SEM399", "A")])  # takes the last seat
    result = svc.commit_enrollment(repo, "R9", 1, "S2", "2026-FALL")
    assert result["approved"] is False and result["rejectionCode"] == d.CAPACITY_FULL


def test_same_file_twice_changes_nothing(repo):
    first = run(repo, "R10", "S1", [("CENG102", "A")])
    again = run(repo, "R10", "S1", [("CENG102", "A")])
    assert first["status"] == d.APPROVED
    assert again["outcome"] == d.DUPLICATE_COMPLETED
    assert repo.sections[("CENG102", "A")].enrolled_count == 1
    assert repo.credit_rows[("S1", "2026-FALL")] == 4
    assert repo.requests["R10"]["duplicates"] == 1


def test_same_id_with_different_content_is_rejected(repo):
    run(repo, "R11", "S1", [("CENG102", "A")])
    outcome = run(repo, "R11", "S1", [("ENGL101", "A")])
    assert outcome["outcome"] == "INVALID"
    assert outcome["rejectionCode"] == d.REGISTRATION_ID_CONFLICT
    assert outcome["registrationId"].startswith("INVALID-")
    assert repo.requests["R11"]["status"] == d.APPROVED  # the first request is untouched


def test_new_request_for_a_course_already_held(repo):
    run(repo, "R12a", "S1", [("CENG102", "A")])
    result = run(repo, "R12b", "S1", [("CENG102", "A")])
    assert result["status"] == d.REJECTED
    assert codes(repo, "R12b")["CENG102"][1] == d.ALREADY_ENROLLED
    assert repo.sections[("CENG102", "A")].enrolled_count == 1


def test_course_already_passed(repo):
    result = run(repo, "R13", "S1", [("CENG101", "A")])
    assert codes(repo, "R13")["CENG101"][1] == d.ALREADY_COMPLETED
    assert result["status"] == d.REJECTED


def test_two_sections_of_one_course_in_one_request(repo):
    repo.add_section("ENGL101", "B", 30, [(4, 540, 720)])
    result = run(repo, "R14", "S1", [("ENGL101", "A"), ("ENGL101", "B")])
    assert result["status"] == d.PARTIALLY_APPROVED
    assert [v[1] for v in codes(repo, "R14").values()] == [d.DUPLICATE_COURSE_IN_REQUEST]


def test_unknown_section(repo):
    result = run(repo, "R15", "S1", [("ENGL101", "Z")])
    assert codes(repo, "R15")["ENGL101"][1] == d.SECTION_NOT_FOUND
    assert result["status"] == d.REJECTED


def test_last_seat_goes_to_one_of_two_students(repo):
    outcomes = [run(repo, f"RS{n}", s, [("SEM399", "A")])["status"] for n, s in enumerate(("S1", "S2", "S3"))]
    assert outcomes.count(d.APPROVED) == 1
    assert repo.sections[("SEM399", "A")].enrolled_count == 1


def test_failed_request_is_reprocessed_without_double_counting(repo):
    payload = {"registrationId": "R16", "studentId": "S1", "semester": "2026-FALL",
               "courses": [{"courseId": "CENG102", "sectionId": "A"}, {"courseId": "ENGL101", "sectionId": "A"}]}
    raw = json.dumps(payload).encode()
    svc.validate_request(repo, raw, "incoming/R16.json")
    for no, (c, s) in enumerate([("CENG102", "A"), ("ENGL101", "A")], start=1):
        svc.evaluate_course(repo, {"registrationId": "R16", "itemNo": no, "studentId": "S1",
                                   "semester": "2026-FALL", "courseId": c, "sectionId": s})
    svc.resolve_selection(repo, "R16", "S1", "2026-FALL")
    svc.commit_enrollment(repo, "R16", 1, "S1", "2026-FALL")  # first course committed, then the run fails
    svc.record_failure(repo, lambda n, t: None, "R16", "CommitCourses")
    assert repo.requests["R16"]["status"] == d.FAILED
    assert repo.requests["R16"]["failed_step"] == "CommitCourses"

    result = run(repo, "R16", "S1", [("CENG102", "A"), ("ENGL101", "A")])
    assert result["status"] == d.APPROVED
    assert repo.requests["R16"]["attempts"] == 2
    assert repo.sections[("CENG102", "A")].enrolled_count == 1
    assert repo.credit_rows[("S1", "2026-FALL")] == 7


def test_invalid_files_are_recorded_and_rejected(repo):
    garbage = svc.validate_request(repo, b"{not json", "incoming/bad.json")
    assert garbage["outcome"] == "INVALID" and garbage["registrationId"].startswith("INVALID-")
    missing = svc.validate_request(repo, b'{"registrationId": "R17", "studentId": "S1"}', "incoming/r17.json")
    assert missing["rejectionCode"] == d.INVALID_REQUEST and missing["registrationId"] == "R17"
    assert repo.requests["R17"]["status"] == d.REJECTED
    assert repo.requests["R17"]["notification"] == "NOT_REQUIRED"


def test_closed_semester_is_invalid(repo):
    repo.semesters["2025-FALL"] = ("CLOSED", "2025-09-15")
    result = run(repo, "R18", "S1", [("ENGL101", "A")], semester="2025-FALL")
    assert result["outcome"] == "INVALID"


def test_notification_failure_keeps_the_registration(repo):
    run(repo, "R19", "S1", [("CENG102", "A")])
    svc.record_failure(repo, lambda n, t: None, "R19", "NotifyStudent", scope="NOTIFICATION")
    assert repo.requests["R19"]["notification"] == "FAILED"
    assert repo.requests["R19"]["status"] == d.APPROVED
    assert repo.sections[("CENG102", "A")].enrolled_count == 1


def test_notification_is_written(repo):
    run(repo, "R20", "S1", [("CENG102", "A")])
    written = {}
    svc.send_notification(repo, lambda name, text: written.update({name: text}), "R20")
    assert "R20.json" in written and repo.requests["R20"]["notification"] == "SENT"


@pytest.mark.parametrize("student", ["SUSP", "UNPAID", "GHOST"])
def test_resolve_selection_is_empty_for_a_student_who_cannot_register(repo, student):
    started = svc.validate_request(
        repo,
        json.dumps({"registrationId": "R-X", "studentId": student, "semester": "2026-FALL",
                    "courses": [{"courseId": "ENGL101", "sectionId": "A"}]}).encode(),
        "incoming/R-X.json",
    )
    assert started["outcome"] == "PROCEED"
    assert svc.resolve_selection(repo, "R-X", student, "2026-FALL") == {"candidates": [], "rejected": []}
