"""Scheduled report: build the figures from SQL, then store the JSON in Blob Storage."""

import json
from datetime import datetime, timezone
from typing import Callable, Dict

from core.errors import PermanentError
from models import domain as d


def build_report(repo, scheduled_time: str, now: datetime = None) -> Dict[str, object]:
    now = now or datetime.now(timezone.utc)
    open_semester = repo.get_open_semester()
    if open_semester is None:
        raise PermanentError("no open semester to report on", "build_report")
    semester_id, start_date = open_semester

    counts = repo.request_counts(semester_id, start_date)
    approved = counts.get(d.APPROVED, 0)
    partial = counts.get(d.PARTIALLY_APPROVED, 0)
    rejected = counts.get(d.REJECTED, 0)
    failed = counts.get(d.FAILED, 0)
    in_progress = counts.get(d.RECEIVED, 0) + counts.get(d.PROCESSING, 0)

    sections, full_sections, warnings = [], [], []
    for row in repo.section_stats(semester_id):
        capacity, enrolled = row["capacity"], row["enrolled"]
        occupancy = round(100.0 * enrolled / capacity, 1) if capacity else 0.0
        label = f'{row["courseId"]}-{row["sectionId"]}'
        if capacity and enrolled >= capacity:
            full_sections.append(label)
        if enrolled != row["enrolledRecount"]:
            warnings.append(
                f"{label}: stored count {enrolled} differs from enrollments count {row['enrolledRecount']}"
            )
        sections.append(
            {
                "courseId": row["courseId"],
                "sectionId": row["sectionId"],
                "capacity": capacity,
                "enrolled": enrolled,
                "remainingCapacity": capacity - enrolled,
                "occupancyPercent": occupancy,
            }
        )

    total = approved + partial + rejected + failed + in_progress
    return {
        "generatedAt": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "scheduledTime": scheduled_time,
        "semester": semester_id,
        "periodStart": str(start_date),
        "periodEnd": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "totals": {
            "processed": approved + partial + rejected,
            "approved": approved,
            "rejected": rejected,
            "partiallyApproved": partial,
            "failed": failed,
            "inProgress": in_progress,
        },
        "sections": sections,
        "fullSections": full_sections,
        "note": "NO_REQUESTS_IN_PERIOD" if total == 0 else None,
        "warnings": warnings,
    }


def report_blob_name(report: Dict[str, object]) -> str:
    stamp = str(report["scheduledTime"]).replace(":", "-")
    return f'{report["semester"]}/report-{stamp}.json'


def store_report(repo, writer: Callable[[str, str], None], report: Dict[str, object]) -> Dict[str, object]:
    name = report_blob_name(report)
    writer(name, json.dumps(report, indent=2))
    repo.record_report_run(report["semester"], name)
    return {"blob": name}
