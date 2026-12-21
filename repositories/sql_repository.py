"""SQL access for the registration system. All SQL in the project lives here."""

from contextlib import contextmanager
from typing import Dict, List, Optional, Tuple

from core.config import fault_injection_enabled
from core.db import connect, translate_db_error
from core.errors import PermanentError, ServiceError
from models import domain as d


class SimulatedDriverError(Exception):
    """Raised by the fault injection gate. It looks like a driver error on purpose."""


class _Reject(Exception):
    """Internal: a business rule stopped a commit, roll the transaction back."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


_FINAL = (d.APPROVED, d.PARTIALLY_APPROVED, d.REJECTED)
_IN_PROGRESS = (d.RECEIVED, d.PROCESSING)


class SqlRegistrationRepository:
    def __init__(self, function_name=None, registration_id=None, connection_factory=connect):
        # function_name and registration_id only matter for fault injection (T9, T10).
        self._function_name = function_name
        self._registration_id = registration_id
        self._connect = connection_factory

    # ---- connection gate -------------------------------------------------

    @contextmanager
    def _tx(self, step):
        """One transaction. Every database access goes through here."""
        try:
            self._inject_fault()
        except Exception as exc:  # noqa: BLE001
            raise translate_db_error(exc, step) from exc
        conn = self._connect()
        try:
            cur = conn.cursor()
            yield cur
            conn.commit()
        except _Reject:
            conn.rollback()
            raise
        except ServiceError:
            conn.rollback()
            raise
        except Exception as exc:  # noqa: BLE001
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
            raise translate_db_error(exc, step) from exc
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    def _inject_fault(self):
        if not (fault_injection_enabled() and self._function_name and self._registration_id):
            return
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                "UPDATE fault_injection "
                "SET remaining = CASE WHEN mode = 'TRANSIENT_ONCE' THEN remaining - 1 ELSE remaining END "
                "OUTPUT inserted.mode "
                "WHERE registration_id = ? AND function_name = ? "
                "AND (mode = 'PERMANENT' OR remaining > 0)",
                (self._registration_id, self._function_name),
            )
            row = cur.fetchone()
            conn.commit()
        finally:
            conn.close()
        if row is None:
            return
        if row[0] == "TRANSIENT_ONCE":
            raise SimulatedDriverError(
                "Msg 40613, Level 20: Database is not currently available (simulated fault)"
            )
        raise SimulatedDriverError("Msg 208, Level 16: Invalid object name (simulated fault)")

    # ---- request lifecycle -----------------------------------------------

    def get_semester_status(self, semester_id) -> Optional[str]:
        with self._tx("get_semester_status") as cur:
            cur.execute("SELECT status FROM semesters WHERE semester_id = ?", (semester_id,))
            row = cur.fetchone()
            return row[0] if row else None

    def open_request(
        self,
        registration_id,
        student_id,
        semester_id,
        payload_hash,
        source_blob,
        courses: List[Tuple[str, str]],
        status=d.PROCESSING,
        rejection_code=None,
    ) -> d.OpenResult:
        """Create the request once. Repeated calls with the same id are detected here."""
        with self._tx("open_request") as cur:
            cur.execute(
                "INSERT INTO registration_requests "
                "(registration_id, student_id, semester_id, status, rejection_code, payload_hash, "
                " source_blob, processed_at) "
                "SELECT ?, ?, ?, ?, ?, ?, ?, CASE WHEN ? = 'REJECTED' THEN SYSUTCDATETIME() END "
                "WHERE NOT EXISTS (SELECT 1 FROM registration_requests WITH (UPDLOCK, HOLDLOCK) "
                "                  WHERE registration_id = ?)",
                (registration_id, student_id, semester_id, status, rejection_code, payload_hash,
                 source_blob, status, registration_id),
            )
            if cur.rowcount == 1:
                for number, (course_id, section_id) in enumerate(courses, start=1):
                    cur.execute(
                        "INSERT INTO registration_items (registration_id, item_no, course_id, section_id) "
                        "VALUES (?, ?, ?, ?)",
                        (registration_id, number, course_id, section_id),
                    )
                return d.OpenResult(d.NEW, status)

            cur.execute(
                "SELECT payload_hash, status, attempt_count FROM registration_requests "
                "WHERE registration_id = ?",
                (registration_id,),
            )
            existing_hash, existing_status, attempts = cur.fetchone()
            if existing_hash.strip() != payload_hash:
                return d.OpenResult(d.CONFLICT, existing_status)

            if existing_status == d.FAILED:
                cur.execute(
                    "UPDATE registration_requests "
                    "SET status = 'PROCESSING', attempt_count = attempt_count + 1, failed_step = NULL, "
                    "    processed_at = NULL, notification_status = 'PENDING' "
                    "WHERE registration_id = ? AND status = 'FAILED'",
                    (registration_id,),
                )
                if cur.rowcount == 1:
                    cur.execute(
                        "UPDATE registration_items "
                        "SET eval_status = 'PENDING', final_status = NULL, rejection_code = NULL "
                        "WHERE registration_id = ? AND (final_status IS NULL OR final_status <> 'APPROVED')",
                        (registration_id,),
                    )
                    return d.OpenResult(d.RETRY, d.PROCESSING, attempts + 1)
                existing_status = d.PROCESSING  # another caller took the retry

            cur.execute(
                "UPDATE registration_requests SET duplicate_count = duplicate_count + 1 "
                "WHERE registration_id = ?",
                (registration_id,),
            )
            outcome = d.DUPLICATE_COMPLETED if existing_status in _FINAL else d.DUPLICATE_IN_PROGRESS
            return d.OpenResult(outcome, existing_status)

    def get_items(self, registration_id) -> List[d.Item]:
        with self._tx("get_items") as cur:
            cur.execute(
                "SELECT item_no, course_id, section_id, credits, eval_status, final_status, rejection_code "
                "FROM registration_items WHERE registration_id = ? ORDER BY item_no",
                (registration_id,),
            )
            return [d.Item(registration_id, *row) for row in cur.fetchall()]

    # ---- reads used by the checks ------------------------------------------

    def get_student(self, student_id) -> Optional[d.Student]:
        with self._tx("get_student") as cur:
            cur.execute(
                "SELECT student_id, full_name, email, status, tuition_paid, max_credits "
                "FROM students WHERE student_id = ?",
                (student_id,),
            )
            row = cur.fetchone()
            if row is None:
                return None
            return d.Student(row[0], row[1], row[2], row[3], bool(row[4]), int(row[5]))

    def get_passed_courses(self, student_id) -> List[str]:
        with self._tx("get_passed_courses") as cur:
            cur.execute(
                "SELECT DISTINCT course_id FROM academic_history WHERE student_id = ? AND status = 'PASSED'",
                (student_id,),
            )
            return [row[0] for row in cur.fetchall()]

    def get_enrollments(self, student_id, semester_id) -> Tuple[List[d.EnrolledSection], int]:
        with self._tx("get_enrollments") as cur:
            cur.execute(
                "SELECT e.course_id, e.section_id, c.credits, e.registration_id "
                "FROM enrollments e JOIN courses c ON c.course_id = e.course_id "
                "WHERE e.student_id = ? AND e.semester_id = ? ORDER BY e.course_id",
                (student_id, semester_id),
            )
            enrolled = [d.EnrolledSection(r[0], r[1], int(r[2]), r[3]) for r in cur.fetchall()]
            cur.execute(
                "SELECT m.course_id, m.section_id, m.day_of_week, m.start_minute, m.end_minute "
                "FROM section_meetings m JOIN enrollments e "
                "  ON e.course_id = m.course_id AND e.section_id = m.section_id AND e.semester_id = m.semester_id "
                "WHERE e.student_id = ? AND e.semester_id = ?",
                (student_id, semester_id),
            )
            by_key: Dict[Tuple[str, str], List[d.Meeting]] = {}
            for course_id, section_id, day, start, end in cur.fetchall():
                by_key.setdefault((course_id, section_id), []).append(d.Meeting(int(day), int(start), int(end)))
            for item in enrolled:
                item.meetings = by_key.get((item.course_id, item.section_id), [])
            cur.execute(
                "SELECT registered_credits FROM student_semester_credits WHERE student_id = ? AND semester_id = ?",
                (student_id, semester_id),
            )
            row = cur.fetchone()
            return enrolled, int(row[0]) if row else 0

    def get_section(self, course_id, section_id, semester_id) -> Optional[d.Section]:
        with self._tx("get_section") as cur:
            cur.execute(
                "SELECT s.capacity, s.enrolled_count, c.credits "
                "FROM course_sections s JOIN courses c ON c.course_id = s.course_id "
                "WHERE s.course_id = ? AND s.section_id = ? AND s.semester_id = ?",
                (course_id, section_id, semester_id),
            )
            row = cur.fetchone()
            if row is None:
                return None
            cur.execute(
                "SELECT day_of_week, start_minute, end_minute FROM section_meetings "
                "WHERE course_id = ? AND section_id = ? AND semester_id = ?",
                (course_id, section_id, semester_id),
            )
            meetings = [d.Meeting(int(r[0]), int(r[1]), int(r[2])) for r in cur.fetchall()]
            return d.Section(course_id, section_id, semester_id, int(row[2]), int(row[0]), int(row[1]), meetings)

    def get_prerequisites(self, course_id) -> List[str]:
        with self._tx("get_prerequisites") as cur:
            cur.execute(
                "SELECT prerequisite_course_id FROM course_prerequisites WHERE course_id = ?",
                (course_id,),
            )
            return [r[0] for r in cur.fetchall()]

    # ---- evaluation results ------------------------------------------------

    def save_evaluation(self, registration_id, item_no, eval_status, rejection_code, credits):
        with self._tx("save_evaluation") as cur:
            cur.execute(
                "UPDATE registration_items SET eval_status = ?, rejection_code = ?, credits = ? "
                "WHERE registration_id = ? AND item_no = ?",
                (eval_status, rejection_code, credits, registration_id, item_no),
            )

    def reject_item(self, registration_id, item_no, rejection_code):
        with self._tx("reject_item") as cur:
            cur.execute(
                "UPDATE registration_items SET eval_status = 'REJECTED', rejection_code = ? "
                "WHERE registration_id = ? AND item_no = ?",
                (rejection_code, registration_id, item_no),
            )

    # ---- commit one course ---------------------------------------------------

    def commit_course(
        self, registration_id, item_no, student_id, semester_id, course_id, section_id, credits, max_credits
    ) -> d.CommitResult:
        """Enrol one course in a single transaction.

        Locks are taken in a fixed order (student credit row, section row, enrollment)
        so concurrent requests cannot deadlock each other. Calling this again for an
        item that already has a final status returns the stored outcome.
        """
        try:
            with self._tx("commit_enrollment") as cur:
                cur.execute(
                    "SELECT final_status, rejection_code FROM registration_items WITH (UPDLOCK) "
                    "WHERE registration_id = ? AND item_no = ?",
                    (registration_id, item_no),
                )
                row = cur.fetchone()
                if row is None:
                    raise PermanentError("registration item not found", "commit_enrollment")
                if row[0] is not None:
                    return d.CommitResult(row[0] == d.APPROVED, row[1], already_done=True)

                # 1. credit counter: create the row if needed, then take it conditionally
                cur.execute(
                    "INSERT INTO student_semester_credits (student_id, semester_id, registered_credits) "
                    "SELECT ?, ?, 0 WHERE NOT EXISTS (SELECT 1 FROM student_semester_credits "
                    "WITH (UPDLOCK, HOLDLOCK) WHERE student_id = ? AND semester_id = ?)",
                    (student_id, semester_id, student_id, semester_id),
                )
                cur.execute(
                    "UPDATE student_semester_credits SET registered_credits = registered_credits + ? "
                    "WHERE student_id = ? AND semester_id = ? AND registered_credits + ? <= ?",
                    (credits, student_id, semester_id, credits, max_credits),
                )
                if cur.rowcount != 1:
                    raise _Reject(d.CREDIT_LIMIT_EXCEEDED)

                # 2. same course already held this semester
                cur.execute(
                    "SELECT 1 FROM enrollments WITH (UPDLOCK, HOLDLOCK) "
                    "WHERE student_id = ? AND semester_id = ? AND course_id = ?",
                    (student_id, semester_id, course_id),
                )
                if cur.fetchone() is not None:
                    raise _Reject(d.ALREADY_ENROLLED)

                # 3. timetable, checked again under the credit row lock
                cur.execute(
                    "SELECT COUNT(*) FROM section_meetings n "
                    "JOIN enrollments e ON e.student_id = ? AND e.semester_id = ? "
                    "JOIN section_meetings m ON m.course_id = e.course_id AND m.section_id = e.section_id "
                    "  AND m.semester_id = e.semester_id AND m.day_of_week = n.day_of_week "
                    "  AND m.start_minute < n.end_minute AND n.start_minute < m.end_minute "
                    "WHERE n.course_id = ? AND n.section_id = ? AND n.semester_id = ?",
                    (student_id, semester_id, course_id, section_id, semester_id),
                )
                if cur.fetchone()[0] > 0:
                    raise _Reject(d.TIMETABLE_CONFLICT)

                # 4. capacity: only one of two competing students can match this row
                cur.execute(
                    "UPDATE course_sections SET enrolled_count = enrolled_count + 1 "
                    "WHERE course_id = ? AND section_id = ? AND semester_id = ? AND enrolled_count < capacity",
                    (course_id, section_id, semester_id),
                )
                if cur.rowcount != 1:
                    raise _Reject(d.CAPACITY_FULL)

                # 5. the enrollment itself and the item result
                cur.execute(
                    "INSERT INTO enrollments (student_id, semester_id, course_id, section_id, registration_id) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (student_id, semester_id, course_id, section_id, registration_id),
                )
                cur.execute(
                    "UPDATE registration_items SET eval_status = 'ELIGIBLE', final_status = 'APPROVED', "
                    "rejection_code = NULL WHERE registration_id = ? AND item_no = ?",
                    (registration_id, item_no),
                )
                return d.CommitResult(True)
        except _Reject as rejection:
            with self._tx("commit_enrollment") as cur:
                cur.execute(
                    "UPDATE registration_items SET eval_status = 'REJECTED', final_status = 'REJECTED', "
                    "rejection_code = ? WHERE registration_id = ? AND item_no = ?",
                    (rejection.code, registration_id, item_no),
                )
            return d.CommitResult(False, rejection.code)

    # ---- finishing a request -------------------------------------------------

    def finalize(self, registration_id, request_rejection_code=None) -> Dict[str, object]:
        """Write final item states and the request verdict. Safe to repeat."""
        with self._tx("finalize_request") as cur:
            if request_rejection_code:
                cur.execute(
                    "UPDATE registration_items SET eval_status = 'REJECTED', final_status = 'REJECTED', "
                    "rejection_code = ? WHERE registration_id = ? AND final_status IS NULL",
                    (request_rejection_code, registration_id),
                )
            else:
                cur.execute(
                    "UPDATE registration_items SET final_status = 'REJECTED', "
                    "rejection_code = COALESCE(rejection_code, 'NOT_PROCESSED') "
                    "WHERE registration_id = ? AND final_status IS NULL",
                    (registration_id,),
                )
            cur.execute(
                "SELECT SUM(CASE WHEN final_status = 'APPROVED' THEN 1 ELSE 0 END), "
                "       SUM(CASE WHEN final_status = 'REJECTED' THEN 1 ELSE 0 END) "
                "FROM registration_items WHERE registration_id = ?",
                (registration_id,),
            )
            approved, rejected = (int(v or 0) for v in cur.fetchone())
            verdict = d.REJECTED if request_rejection_code else d.request_verdict(approved, rejected)
            cur.execute(
                "UPDATE registration_requests SET status = ?, rejection_code = ?, processed_at = SYSUTCDATETIME() "
                "WHERE registration_id = ? AND status IN ('RECEIVED', 'PROCESSING', ?, ?, ?)",
                (verdict, request_rejection_code, registration_id, d.APPROVED, d.PARTIALLY_APPROVED, d.REJECTED),
            )
            return {"status": verdict, "approved": approved, "rejected": rejected}

    def mark_failed(self, registration_id, failed_step):
        with self._tx("record_failure") as cur:
            cur.execute(
                "UPDATE registration_requests SET status = 'FAILED', failed_step = ?, "
                "processed_at = SYSUTCDATETIME() "
                "WHERE registration_id = ? AND status IN ('RECEIVED', 'PROCESSING')",
                (failed_step, registration_id),
            )
            return cur.rowcount == 1

    def set_notification_status(self, registration_id, status):
        with self._tx("set_notification_status") as cur:
            cur.execute(
                "UPDATE registration_requests SET notification_status = ? WHERE registration_id = ?",
                (status, registration_id),
            )

    def get_request_summary(self, registration_id) -> Optional[Dict[str, object]]:
        with self._tx("get_request_summary") as cur:
            cur.execute(
                "SELECT r.registration_id, r.student_id, r.semester_id, r.status, r.rejection_code, "
                "       s.email, s.full_name "
                "FROM registration_requests r LEFT JOIN students s ON s.student_id = r.student_id "
                "WHERE r.registration_id = ?",
                (registration_id,),
            )
            row = cur.fetchone()
            if row is None:
                return None
            summary = {
                "registrationId": row[0], "studentId": row[1], "semester": row[2],
                "status": row[3], "rejectionCode": row[4], "email": row[5], "studentName": row[6],
            }
            cur.execute(
                "SELECT item_no, course_id, section_id, final_status, rejection_code "
                "FROM registration_items WHERE registration_id = ? ORDER BY item_no",
                (registration_id,),
            )
            summary["courses"] = [
                {"itemNo": r[0], "courseId": r[1], "sectionId": r[2], "result": r[3], "rejectionCode": r[4]}
                for r in cur.fetchall()
            ]
            return summary

    # ---- reporting -----------------------------------------------------------

    def get_open_semester(self):
        with self._tx("get_open_semester") as cur:
            cur.execute(
                "SELECT TOP 1 semester_id, start_date FROM semesters WHERE status = 'OPEN' "
                "ORDER BY start_date DESC"
            )
            row = cur.fetchone()
            return (row[0], row[1]) if row else None

    def request_counts(self, semester_id, since) -> Dict[str, int]:
        with self._tx("request_counts") as cur:
            cur.execute(
                "SELECT status, COUNT(*) FROM registration_requests "
                "WHERE semester_id = ? OR (semester_id IS NULL AND received_at >= ?) GROUP BY status",
                (semester_id, since),
            )
            return {r[0]: int(r[1]) for r in cur.fetchall()}

    def section_stats(self, semester_id):
        with self._tx("section_stats") as cur:
            cur.execute(
                "SELECT s.course_id, s.section_id, s.capacity, s.enrolled_count, "
                "       (SELECT COUNT(*) FROM enrollments e WHERE e.course_id = s.course_id "
                "          AND e.section_id = s.section_id AND e.semester_id = s.semester_id) "
                "FROM course_sections s WHERE s.semester_id = ? ORDER BY s.course_id, s.section_id",
                (semester_id,),
            )
            return [
                {"courseId": r[0], "sectionId": r[1], "capacity": int(r[2]),
                 "enrolled": int(r[3]), "enrolledRecount": int(r[4])}
                for r in cur.fetchall()
            ]

    def record_report_run(self, semester_id, blob_name):
        with self._tx("record_report_run") as cur:
            cur.execute(
                "INSERT INTO report_runs (semester_id, blob_name) "
                "SELECT ?, ? WHERE NOT EXISTS (SELECT 1 FROM report_runs WHERE blob_name = ?)",
                (semester_id, blob_name, blob_name),
            )
