"""Business rules as plain functions. No database access happens here."""

from typing import Dict, Iterable, List, Optional, Set, Tuple

from models import domain as d
from models.domain import request_verdict  # noqa: F401  (re-exported for callers)


def student_rejection(student: Optional[d.Student]) -> Optional[str]:
    """Student-level checks. A code rejects the whole request."""
    if student is None:
        return d.STUDENT_NOT_FOUND
    if student.status != "ACTIVE":
        return d.STUDENT_INELIGIBLE
    if not student.tuition_paid:
        return d.TUITION_UNPAID
    return None


def evaluate_course(
    section: Optional[d.Section],
    prerequisites: Iterable[str],
    passed_courses: Set[str],
    enrolled: List[d.EnrolledSection],
    registration_id: str,
    course_id: str,
) -> Optional[str]:
    """Course-level checks that do not depend on other courses in the same request.

    Returns a rejection code, or None when the course can be a candidate.
    """
    if section is None:
        return d.SECTION_NOT_FOUND

    current = next((e for e in enrolled if e.course_id == course_id), None)
    if current is not None and current.registration_id == registration_id:
        # committed by an earlier attempt of this same request
        return None
    if course_id in passed_courses:
        return d.ALREADY_COMPLETED
    if current is not None:
        return d.ALREADY_ENROLLED
    if any(p not in passed_courses for p in prerequisites):
        return d.PREREQUISITE_NOT_MET
    if section.enrolled_count >= section.capacity:
        return d.CAPACITY_FULL
    return None


def meetings_conflict(a: Iterable[d.Meeting], b: Iterable[d.Meeting]) -> bool:
    b = list(b)
    return any(x.overlaps(y) for x in a for y in b)


def select_candidates(
    items: List[d.Item],
    sections: Dict[int, d.Section],
    enrolled: List[d.EnrolledSection],
    registered_credits: int,
    max_credits: int,
) -> Tuple[List[int], Dict[int, str]]:
    """Decide which evaluated courses can go forward, in request order.

    Request order is the priority: earlier courses win timetable and credit
    conflicts. Courses already committed by an earlier attempt are kept as they
    are and are not counted twice.

    Returns (candidate item numbers, {item number: rejection code}).
    """
    candidates: List[int] = []
    rejected: Dict[int, str] = {}
    taken_courses: Set[str] = set()
    taken_meetings: List[d.Meeting] = [m for e in enrolled for m in e.meetings]
    credits = registered_credits

    for item in sorted(items, key=lambda i: i.item_no):
        if item.eval_status == "REJECTED":
            continue
        if item.final_status == "APPROVED":
            taken_courses.add(item.course_id)
            continue

        if item.course_id in taken_courses:
            rejected[item.item_no] = d.DUPLICATE_COURSE_IN_REQUEST
            continue
        section = sections.get(item.item_no)
        if section is None:
            rejected[item.item_no] = d.SECTION_NOT_FOUND
            continue
        if meetings_conflict(section.meetings, taken_meetings):
            rejected[item.item_no] = d.TIMETABLE_CONFLICT
            continue
        if credits + section.credits > max_credits:
            rejected[item.item_no] = d.CREDIT_LIMIT_EXCEEDED
            continue

        candidates.append(item.item_no)
        taken_courses.add(item.course_id)
        taken_meetings.extend(section.meetings)
        credits += section.credits

    return candidates, rejected
