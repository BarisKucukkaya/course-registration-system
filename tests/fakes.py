"""In-memory stand-in for SqlRegistrationRepository, used by the unit tests only.

It follows the same rules as the SQL (one request per id, conditional credit and
capacity updates) so the service layer can be tested without a database. The SQL
itself is exercised by tests/integration against a real SQL Server.
"""

from models import domain as d


class InMemoryRepository:
    def __init__(self):
        self.semesters = {"2026-FALL": ("OPEN", "2026-09-14")}
        self.students = {}
        self.credits_of = {}  # course_id -> credits
        self.prereqs = {}
        self.passed = {}
        self.sections = {}  # (course, section) -> Section
        self.enrollments = []  # EnrolledSection plus student/semester
        self._enroll_owner = []  # (student, semester, EnrolledSection)
        self.requests = {}
        self.items = {}
        self.credit_rows = {}
        self.reports = []
        self.notification = {}

    # ---- setup helpers ----
    def add_student(self, sid, status="ACTIVE", paid=True, max_credits=30):
        self.students[sid] = d.Student(sid, sid, f"{sid}@example.edu", status, paid, max_credits)

    def add_course(self, cid, credits, prereqs=()):
        self.credits_of[cid] = credits
        self.prereqs[cid] = list(prereqs)

    def add_section(self, cid, sec, capacity, meetings=(), enrolled=0):
        self.sections[(cid, sec)] = d.Section(
            cid, sec, "2026-FALL", self.credits_of[cid], capacity, enrolled, [d.Meeting(*m) for m in meetings]
        )

    # ---- repository interface ----
    def get_semester_status(self, semester_id):
        return self.semesters.get(semester_id, (None,))[0]

    def open_request(self, rid, student_id, semester_id, payload_hash, blob, courses,
                     status=d.PROCESSING, rejection_code=None):
        if rid not in self.requests:
            self.requests[rid] = {"hash": payload_hash, "status": status, "student": student_id,
                                  "semester": semester_id, "attempts": 1, "duplicates": 0,
                                  "code": rejection_code, "notification": "PENDING", "failed_step": None}
            self.items[rid] = [d.Item(rid, n, c, s) for n, (c, s) in enumerate(courses, 1)]
            return d.OpenResult(d.NEW, status)
        req = self.requests[rid]
        if req["hash"] != payload_hash:
            return d.OpenResult(d.CONFLICT, req["status"])
        if req["status"] == d.FAILED:
            req.update(status=d.PROCESSING, failed_step=None, attempts=req["attempts"] + 1)
            for i in self.items[rid]:
                if i.final_status != d.APPROVED:
                    i.eval_status, i.final_status, i.rejection_code = "PENDING", None, None
            return d.OpenResult(d.RETRY, d.PROCESSING, req["attempts"])
        req["duplicates"] += 1
        final = req["status"] in (d.APPROVED, d.PARTIALLY_APPROVED, d.REJECTED)
        return d.OpenResult(d.DUPLICATE_COMPLETED if final else d.DUPLICATE_IN_PROGRESS, req["status"])

    def get_items(self, rid):
        return list(self.items[rid])

    def get_student(self, sid):
        return self.students.get(sid)

    def get_passed_courses(self, sid):
        return list(self.passed.get(sid, []))

    def get_enrollments(self, sid, semester):
        rows = [e for (s, sem, e) in self._enroll_owner if s == sid and sem == semester]
        return list(rows), self.credit_rows.get((sid, semester), 0)

    def get_section(self, cid, sec, semester):
        return self.sections.get((cid, sec))

    def get_prerequisites(self, cid):
        return list(self.prereqs.get(cid, []))

    def save_evaluation(self, rid, no, eval_status, code, credits):
        item = self.items[rid][no - 1]
        item.eval_status, item.rejection_code, item.credits = eval_status, code, credits

    def reject_item(self, rid, no, code):
        item = self.items[rid][no - 1]
        item.eval_status, item.rejection_code = "REJECTED", code

    def commit_course(self, rid, no, sid, semester, cid, sec, credits, max_credits):
        item = self.items[rid][no - 1]
        if item.final_status is not None:
            return d.CommitResult(item.final_status == d.APPROVED, item.rejection_code, already_done=True)

        def reject(code):
            item.eval_status, item.final_status, item.rejection_code = "REJECTED", d.REJECTED, code
            return d.CommitResult(False, code)

        used = self.credit_rows.get((sid, semester), 0)
        if used + credits > max_credits:
            return reject(d.CREDIT_LIMIT_EXCEEDED)
        mine = [e for (s, sem, e) in self._enroll_owner if s == sid and sem == semester]
        if any(e.course_id == cid for e in mine):
            return reject(d.ALREADY_ENROLLED)
        section = self.sections[(cid, sec)]
        if any(m.overlaps(x) for e in mine for m in e.meetings for x in section.meetings):
            return reject(d.TIMETABLE_CONFLICT)
        if section.enrolled_count >= section.capacity:
            return reject(d.CAPACITY_FULL)
        section.enrolled_count += 1
        self.credit_rows[(sid, semester)] = used + credits
        self._enroll_owner.append(
            (sid, semester, d.EnrolledSection(cid, sec, credits, rid, list(section.meetings)))
        )
        item.eval_status, item.final_status, item.rejection_code = "ELIGIBLE", d.APPROVED, None
        return d.CommitResult(True)

    def finalize(self, rid, request_rejection_code=None):
        for i in self.items[rid]:
            if i.final_status is None:
                i.final_status = d.REJECTED
                i.rejection_code = request_rejection_code or i.rejection_code or "NOT_PROCESSED"
        approved = sum(i.final_status == d.APPROVED for i in self.items[rid])
        rejected = sum(i.final_status == d.REJECTED for i in self.items[rid])
        verdict = d.REJECTED if request_rejection_code else d.request_verdict(approved, rejected)
        self.requests[rid].update(status=verdict, code=request_rejection_code)
        return {"status": verdict, "approved": approved, "rejected": rejected}

    def mark_failed(self, rid, step):
        req = self.requests[rid]
        if req["status"] in (d.RECEIVED, d.PROCESSING):
            req.update(status=d.FAILED, failed_step=step)
            return True
        return False

    def set_notification_status(self, rid, status):
        self.requests[rid]["notification"] = status

    def get_request_summary(self, rid):
        req = self.requests[rid]
        student = self.students.get(req["student"])
        return {
            "registrationId": rid, "studentId": req["student"], "semester": req["semester"],
            "status": req["status"], "rejectionCode": req["code"],
            "email": student.email if student else None, "studentName": student.full_name if student else None,
            "courses": [{"itemNo": i.item_no, "courseId": i.course_id, "sectionId": i.section_id,
                         "result": i.final_status, "rejectionCode": i.rejection_code} for i in self.items[rid]],
        }

    # reporting
    def get_open_semester(self):
        return ("2026-FALL", "2026-09-14")

    def request_counts(self, semester_id, since):
        counts = {}
        for req in self.requests.values():
            counts[req["status"]] = counts.get(req["status"], 0) + 1
        return counts

    def section_stats(self, semester_id):
        recount = {}
        for (_, _, e) in self._enroll_owner:
            recount[(e.course_id, e.section_id)] = recount.get((e.course_id, e.section_id), 0) + 1
        return [
            {"courseId": c, "sectionId": s, "capacity": sec.capacity, "enrolled": sec.enrolled_count,
             "enrolledRecount": recount.get((c, s), 0)}
            for (c, s), sec in sorted(self.sections.items())
        ]

    def record_report_run(self, semester_id, blob_name):
        if blob_name not in self.reports:
            self.reports.append(blob_name)
