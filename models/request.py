import hashlib
import json
from typing import List

from pydantic import BaseModel, ConfigDict, Field, ValidationError

MAX_PAYLOAD_BYTES = 64 * 1024
MAX_COURSES = 10


class CourseRef(BaseModel):
    model_config = ConfigDict(extra="ignore")

    courseId: str = Field(pattern=r"^[A-Z]{2,6}[0-9]{3,4}$")
    sectionId: str = Field(pattern=r"^[A-Z0-9]{1,8}$")


class RegistrationPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    registrationId: str = Field(pattern=r"^[A-Za-z0-9-]{1,40}$")
    studentId: str = Field(pattern=r"^[A-Za-z0-9-]{1,20}$")
    semester: str = Field(pattern=r"^[0-9]{4}-(FALL|SPRING|SUMMER)$")
    courses: List[CourseRef] = Field(min_length=1, max_length=MAX_COURSES)

    def canonical_hash(self) -> str:
        """Hash of the meaningful content, independent of whitespace and key order."""
        canonical = json.dumps(
            {
                "registrationId": self.registrationId,
                "studentId": self.studentId,
                "semester": self.semester,
                "courses": [[c.courseId, c.sectionId] for c in self.courses],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def parse_payload(raw: bytes):
    """Return (payload, None) for a valid request or (None, reason) otherwise."""
    if len(raw) > MAX_PAYLOAD_BYTES:
        return None, "file larger than 64 KB"
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return None, "not valid JSON"
    if not isinstance(data, dict):
        return None, "JSON root must be an object"
    try:
        return RegistrationPayload.model_validate(data), None
    except ValidationError as exc:
        first = exc.errors()[0]
        location = ".".join(str(part) for part in first["loc"])
        return None, f"{location}: {first['msg']}"


def raw_hash(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def salvage_registration_id(raw: bytes):
    """Best effort: read a usable registrationId from an otherwise invalid file."""
    try:
        data = json.loads(raw.decode("utf-8-sig"))
        value = data.get("registrationId") if isinstance(data, dict) else None
    except (UnicodeDecodeError, ValueError):
        return None
    if isinstance(value, str) and 1 <= len(value) <= 40 and all(
        ch.isalnum() or ch == "-" for ch in value
    ):
        return value
    return None
