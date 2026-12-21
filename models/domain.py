from dataclasses import dataclass, field
from typing import List, Optional

# Rejection codes
INVALID_REQUEST = "INVALID_REQUEST"
REGISTRATION_ID_CONFLICT = "REGISTRATION_ID_CONFLICT"
STUDENT_NOT_FOUND = "STUDENT_NOT_FOUND"
STUDENT_INELIGIBLE = "STUDENT_INELIGIBLE"
TUITION_UNPAID = "TUITION_UNPAID"
SECTION_NOT_FOUND = "SECTION_NOT_FOUND"
ALREADY_COMPLETED = "ALREADY_COMPLETED"
ALREADY_ENROLLED = "ALREADY_ENROLLED"
PREREQUISITE_NOT_MET = "PREREQUISITE_NOT_MET"
CAPACITY_FULL = "CAPACITY_FULL"
TIMETABLE_CONFLICT = "TIMETABLE_CONFLICT"
CREDIT_LIMIT_EXCEEDED = "CREDIT_LIMIT_EXCEEDED"
DUPLICATE_COURSE_IN_REQUEST = "DUPLICATE_COURSE_IN_REQUEST"

# Outcomes of opening a request
NEW = "NEW"
RETRY = "RETRY"
DUPLICATE_COMPLETED = "DUPLICATE_COMPLETED"
DUPLICATE_IN_PROGRESS = "DUPLICATE_IN_PROGRESS"
CONFLICT = "CONFLICT"

# Request statuses
RECEIVED = "RECEIVED"
PROCESSING = "PROCESSING"
APPROVED = "APPROVED"
PARTIALLY_APPROVED = "PARTIALLY_APPROVED"
REJECTED = "REJECTED"
FAILED = "FAILED"


@dataclass(frozen=True)
class Meeting:
    day: int
    start: int  # minutes after midnight
    end: int

    def overlaps(self, other: "Meeting") -> bool:
        # back-to-back classes (end == start) do not overlap
        return self.day == other.day and self.start < other.end and other.start < self.end


@dataclass
class Student:
    student_id: str
    full_name: str
    email: str
    status: str
    tuition_paid: bool
    max_credits: int


@dataclass
class Section:
    course_id: str
    section_id: str
    semester_id: str
    credits: int
    capacity: int
    enrolled_count: int
    meetings: List[Meeting] = field(default_factory=list)


@dataclass
class EnrolledSection:
    course_id: str
    section_id: str
    credits: int
    registration_id: str
    meetings: List[Meeting] = field(default_factory=list)


@dataclass
class Item:
    registration_id: str
    item_no: int
    course_id: str
    section_id: str
    credits: Optional[int] = None
    eval_status: str = "PENDING"
    final_status: Optional[str] = None
    rejection_code: Optional[str] = None


@dataclass
class OpenResult:
    outcome: str
    status: Optional[str] = None
    attempt_count: int = 1


@dataclass
class CommitResult:
    approved: bool
    rejection_code: Optional[str] = None
    already_done: bool = False


def request_verdict(approved: int, rejected: int) -> str:
    """Overall request status from the number of approved and rejected courses."""
    if approved == 0:
        return REJECTED
    if rejected == 0:
        return APPROVED
    return PARTIALLY_APPROVED
