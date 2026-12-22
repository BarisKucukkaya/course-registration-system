# Test scenarios and results

The column "Actual result, Azure run" comes from the deployed workflows. The column "Actual result, local SQL run" is an additional check from `python tests/e2e/run_scenarios.py` against a local SQL Server 2022 container (16 of 16 checks passed). It exercises the service layer and the database in the same order as the workflow, with retries and the failure handler imitated by the script.

Run order: reset the database (`python scripts/init_db.py --reset --fault-table`), upload the files in this order: reg-1001, reg-1003, reg-invalid, reg-1004, reg-1002, reg-1006, reg-1009, reg-1007, reg-1008, reg-1005, reg-1010, reg-1011, then the duplicates (reg-1001 again and reg-1001-different-content). reg-1006 must come before reg-1007, because REG-1007 takes the only CENG399 seat that REG-1006 asks for, then read the results from `registration_requests`, `registration_items` and the workflow run history. Fault injection is switched on only for T9 and T10.

Sample files are in `samples/registrations/`. All data is fictional.

| Test | Scenario | Input | Expected result | Actual result, local SQL run | Actual result, Azure run |
|---|---|---|---|---|---|
| T1 | Valid registration request | `reg-1001.json` (S1001: CENG102-A, MATH102-A, ENGL101-A) | Status `APPROVED`, three enrolment rows | APPROVED, CENG102, MATH102 and ENGL101 approved | APPROVED, `attempt_count` 1, three enrolment rows (CENG102, MATH102, ENGL101), one workflow run, run Succeeded |
| T2 | Invalid or ineligible student | `reg-1003.json` (S1003, suspended) and `reg-invalid.json` (no courses) | `REJECTED` with `STUDENT_INELIGIBLE`, and `REJECTED` with `INVALID_REQUEST`, no enrolment rows | REJECTED with STUDENT_INELIGIBLE. Invalid file REJECTED with INVALID_REQUEST | REG-1003 REJECTED with STUDENT_INELIGIBLE (both items rejected, no enrolment rows). Invalid file REJECTED with INVALID_REQUEST, no enrolment rows. Both runs Succeeded |
| T3 | Outstanding tuition | `reg-1004.json` (S1004) | `REJECTED` with `TUITION_UNPAID`, no enrolment rows | REJECTED with TUITION_UNPAID | REJECTED with TUITION_UNPAID, no enrolment rows, run Succeeded |
| T4 | Prerequisite not satisfied | `reg-1002.json` (S1002: CENG201-A, CENG305-A, MATH102-A) | `PARTIALLY_APPROVED`, CENG305 rejected with `PREREQUISITE_NOT_MET`, other courses evaluated | PARTIALLY_APPROVED. CENG305 rejected with PREREQUISITE_NOT_MET, CENG201 and MATH102 approved | PARTIALLY_APPROVED. CENG305 rejected with PREREQUISITE_NOT_MET, CENG201 and MATH102 approved, run Succeeded |
| T5 | Section without capacity | `reg-1009.json` (S1002: PHYS101-A, full) and `reg-1007.json`, `reg-1008.json` (two students, one seat in CENG399-A) | PHYS101 rejected with `CAPACITY_FULL`. One of 1007 and 1008 approved, the other rejected with `CAPACITY_FULL` | PHYS101 rejected with CAPACITY_FULL. REG-1007 approved, REG-1008 rejected, CENG399 enrolled_count = 1 | PHYS101 rejected with CAPACITY_FULL. REG-1007 approved, REG-1008 rejected with CAPACITY_FULL, CENG399-A enrolled_count 1 of 1, PHYS101-A 1 of 1 |
| T6 | Several courses in one request | `reg-1001.json`, `reg-1002.json`, `reg-1006.json` | Every requested course has its own decision in `registration_items` | No item left in PENDING after REG-1001, REG-1002 and REG-1006 | REG-1001 (3 items), REG-1002 (3 items) and REG-1006 (4 items) each have one decision per course. No item in PENDING among all 18 items |
| T7 | Timetable conflict | `reg-1005.json` (S1002: CENG210-A Mon 10:00-12:00, ENGL101-A Mon 11:00-13:00) | CENG210 approved, ENGL101 rejected with `TIMETABLE_CONFLICT` | CENG210 approved, ENGL101 rejected with TIMETABLE_CONFLICT | CENG210 approved, ENGL101 rejected with TIMETABLE_CONFLICT |
| T8 | Credit limit exceeded | `reg-1006.json` (S1005, limit 12 credits) | Courses that fit are approved in request order, CENG399 rejected with `CREDIT_LIMIT_EXCEEDED`, total never above 12 | CENG399 rejected with CREDIT_LIMIT_EXCEEDED, registered credits 11 of 12 | Three courses approved, CENG399 rejected with CREDIT_LIMIT_EXCEEDED, S1005 registered credits 11 of 12 |
| T9 | Temporary service failure | `reg-1010.json` with a `TRANSIENT_ONCE` fault on `evaluate_course` | First call returns 503, the action is retried, run succeeds, request approved | APPROVED after 1 retry of evaluate_course | REG-1010 APPROVED. Retry history of `EvaluateCourse` shows one retry: first attempt `ServiceUnavailable` (503), second attempt succeeded. `EvaluateCourses` took 8 s because of the retry wait. Fault row consumed (`remaining` 0), run Succeeded |
| T10 | Permanent service failure | `reg-1011.json` with a `PERMANENT` fault on `evaluate_course` | Call returns 424, no retry, request `FAILED` with `failed_step = EvaluateCourses`, run ends Failed | FAILED, failed_step = EvaluateCourses, no retry | REG-1011 FAILED with `failed_step = EvaluateCourses`. `EvaluateCourse` returned HTTP 424 (`FailedDependency`) with `errorType PERMANENT`, `step get_section` and the message "Invalid object name (simulated fault)". It failed after a single attempt of 11 ms, so there was no retry. `HandleFailure` ran (`FindFailedStep`, `RecordFailure`, `FailRun`), notification skipped, run Failed |
| T11 | Duplicate request | `reg-1001.json` again, then `reg-1001-different-content.json` | First: ignored, `duplicate_count` increases, counters unchanged. Second: rejected with `REGISTRATION_ID_CONFLICT` | First file: DUPLICATE_COMPLETED, duplicate_count = 1, CENG102 enrolled_count unchanged. Second file: REGISTRATION_ID_CONFLICT | First file: run Succeeded, `duplicate_count` of REG-1001 went from 4 to 5, no function call beyond the duplicate check, enrolment counters unchanged. Second file: stored as `INVALID-<hash>` with `REGISTRATION_ID_CONFLICT`, `notification_status = NOT_REQUIRED`, REG-1001 untouched |
| T12 | Successful registration | `reg-1001.json` | Rows in `enrollments`, `enrolled_count` of each section +1, `registered_credits` updated, notification file in `notifications` | 3 enrolment rows, CENG102 enrolled_count = 1, credits = 11, notification file written | `REG-1001.json` in `notifications` (586 bytes): recipient, student name, status APPROVED and three course decisions. The file was written once and not rewritten by the duplicate uploads of T11 (last modified time unchanged) |
| T13 | Scheduled execution | `la-report` enabled | A report blob appears every 5 minutes in `reports` with totals, per section figures, full sections and timestamp | Report stored. Totals: 12 processed, 3 approved, 6 rejected, 3 partially approved, 1 failed. Full sections: CENG399-A, PHYS101-A | `la-report` ran at 4:03:50 and 4:08:50 (five minutes apart), both Succeeded, each wrote `2026-FALL/report-<scheduledTime>.json` to `reports`. Latest blob: 21 processed, 7 approved, 11 rejected, 3 partially approved, 0 failed, 0 in progress, per section capacity, enrolled, remaining capacity and occupancy percent, full sections CENG399-A, CENG420-A, PHYS101-A, `generatedAt` and `scheduledTime`. Totals match `registration_requests` (18 requests of the semester plus 3 invalid files) |

## Extra checks

| Check | Expected result | Actual result |
|---|---|---|
| `.txt` file uploaded to `incoming` | No workflow run | No run started. Run history has no entry between the previous run and the next upload |
| File uploaded to another container | No workflow run | `reg-1001.json` uploaded to `deadletter`, no run started |
| Notification step fails | `notification_status = FAILED`, run Succeeded, no enrolment repeated | `reg-1030.json` with a `PERMANENT` fault on `send_notification`. REG-1030 APPROVED, one enrolment row (S1017, CENG101), CENG101-A enrolled_count 2 of 40, `notification_status = FAILED`, no `REG-1030.json` in `notifications`. Run history: `NotifyStudent` Failed, `NotificationScope` Failed, `HandleNotificationFailure` Succeeded, `HandleFailure` skipped, run Succeeded |
| Failed request notice | A short notice for the student when a request ends `FAILED` | `REG-1003-failed.json` and `REG-1011-failed.json` exist in `notifications` (19 blobs in total: 17 decisions and 2 failure notices) |
| Re-upload of a `FAILED` request after the fault is removed | Request completes, `attempt_count = 2` | REG-1011 APPROVED with `attempt_count = 2`, notification SENT |
| Report with no registration requests | Totals 0, `note = NO_REQUESTS_IN_PERIOD` | With the extra open semester 2027-SPRING (`db/test_empty_period.sql`) the report `2027-SPRING/report-2026-12-20T13-18-00Z.json` has all totals 0, one section CENG101-A with 40 free seats, `fullSections` empty and `note = NO_REQUESTS_IN_PERIOD` |

## Consistency checks after T1 to T8 (Azure)

| Check | Result |
|---|---|
| `enrolled_count` of every section equals the number of `enrollments` rows of that section | No difference found |
| Enrolment rows belonging to a `REJECTED` request | 0 |
| Items left in `PENDING` | 0 |
| Notification status | `SENT` for the nine requests that went through evaluation, `NOT_REQUIRED` for an invalid file (see below) |
| Workflow runs per uploaded file | One run each, all Succeeded |

## Concurrency and limit scenarios (Azure, fault injection off)

Extra data: `db/test_data_extra.sql` (students S1012 to S1017, course CENG420 with one seat, S1016 with an 8 credit limit).

| Scenario | Input | Expected result | Actual result |
|---|---|---|---|
| Four students, one seat, uploaded in parallel | `reg-1012.json` to `reg-1015.json` | Exactly one approved, three `CAPACITY_FULL`, `enrolled_count` 1 of 1 | REG-1013 APPROVED, REG-1012, REG-1014 and REG-1015 REJECTED. CENG420-A 1 of 1, one enrolment row (S1013) |
| Same student, two requests, credit limit 8, uploaded in parallel | `reg-1020.json` (CENG101, MATH101), `reg-1021.json` (ENGL101) | Registered credits never above 8 | REG-1020 APPROVED (8 credits), REG-1021 REJECTED. Enrolment rows for S1016: CENG101 and MATH101 only |
| Invalid file, second sample | `reg-invalid-2.json` (no courses) | `REJECTED`, `INVALID_REQUEST`, notification `NOT_REQUIRED` | REG-1098 REJECTED, INVALID_REQUEST, `NOT_REQUIRED` |

## Monitoring checks (Azure)

| Check | Result |
|---|---|
| Logic Apps runtime logs in Log Analytics | Within three hours, `AzureDiagnostics` held 1422 action rows, 48 run rows and 46 trigger rows for `la-registration`, plus 442 metric rows |
| One log line per function call in Application Insights | REG-1030 produced exactly ten trace lines, one per call (`get_academic_history`, `check_student`, `get_current_enrollments`, `evaluate_course`, `resolve_selection`, `commit_enrollment`, `finalize_request`, `send_notification` with `function_error`, `record_failure`). The earlier duplicate lines are gone |

## Defects found during the Azure run

| Defect | Fix |
|---|---|
| Event Grid redelivered each storage event up to five times, because the workflow ended without answering the HTTP call. The duplicate guard absorbed the extra runs, but `duplicate_count` was inflated | The workflow now answers every storage event with HTTP 200 before processing starts. One upload gives one run |
| `EvaluateCourses` failed with `InvalidTemplate` for a request with an ineligible student, because `createArray()` was called without arguments | Replaced with `json('[]')`, unit test added |
| `db/test_empty_period_cleanup.sql` failed on the foreign key from `report_runs` to `semesters` | The cleanup script now removes the `report_runs` rows of the test semester first |
| An invalid file left `notification_status` at `PENDING` | Set to `NOT_REQUIRED` when the invalid request is stored, unit test extended. The row `REG-1099` was stored before the fix and still shows `PENDING`. It was left unchanged on purpose, as the record of this defect. Later invalid files (for example `REG-1098`) show `NOT_REQUIRED` |

## Function calls per request (Application Insights, Azure)

Counted from the `requests` table of Application Insights and joined to the registration id through the operation id. Each cell is the number of HTTP calls the workflow made to that function.

| Request | check_student, get_academic_history, get_current_enrollments | evaluate_course | resolve_selection | commit_enrollment | finalize_request | send_notification | record_failure |
|---|---|---|---|---|---|---|---|
| REG-1001 | 1 each, started together | 3 | 1 | 3 | 1 | 1 | 0 |
| REG-1002 | 1 each | 3 | 1 | 2 | 1 | 1 | 0 |
| REG-1003 | 2 each (two attempts) | 0 | 1 | 0 | 1 | 1 | 1 (first attempt) |
| REG-1004 | 1 each | 0 | 1 | 0 | 1 | 1 | 0 |
| REG-1005 | 1 each | 2 | 1 | 1 | 1 | 1 | 0 |
| REG-1006 | 1 each | 4 | 1 | 3 | 1 | 1 | 0 |
| REG-1007 | 1 each | 1 | 1 | 1 | 1 | 1 | 0 |
| REG-1008 | 1 each | 1 | 1 | 0 | 1 | 1 | 0 |
| REG-1009 | 1 each | 1 | 1 | 0 | 1 | 1 | 0 |
| REG-1010 | 1 each | 2 (503, then 200) | 1 | 1 | 1 | 1 | 0 |
| REG-1011 | 1 each | 1 (424, no retry) | 0 | 0 | 0 | 0 | 1 |

What the table shows:

- `evaluate_course` is called once per requested course (For each), and not at all for an ineligible student (REG-1003, REG-1004).
- `commit_enrollment` is called only for approved courses, so it matches the number of enrolment rows.
- The duplicate uploads in T11 and the earlier Event Grid redeliveries produced no extra calls for REG-1001.
- REG-1010 shows the retry (503 followed by 200). REG-1011 shows a single 424 followed by `record_failure`, with no later steps.
- `build_report` and `store_report` are not listed because `la-report` had not been enabled when these counts were taken.

## Evidence screenshots

Portal screenshots taken from the deployed system are in `docs/evidence/`.

| File | Shows |
|---|---|
| `01-function-app-12-functions.jpg` | The 12 functions of the Function App |
| `02-logic-app-run-history.jpg` | Run history of `la-registration` |
| `03a-run-condition-and-parallel.jpg`, `03b-run-parallel-and-foreach.jpg` | Condition, the three parallel reads and the For each loops of one run |
| `04-sql-requests-duplicates.png` | `registration_requests` with status, attempt and duplicate counters (T11) |
| `05-sql-race-and-credit-limit.jpg` | Last seat race and credit limit results in SQL |
| `06-sql-notification-failure-reg1030.jpg`, `10-run-notification-failure-reg1030.jpg` | Notification failure: stored status and the run |
| `07-notification-blob-reg1001.jpg` | Notification file of REG-1001 (T12) |
| `08-log-analytics-logic-app-logs.jpg`, `09-app-insights-reg1030-traces.jpg` | Log Analytics workflow logs and Application Insights function traces |
| `11-report-2026-fall-totals.jpg`, `12-report-2026-fall-full-sections.jpg` | Scheduled report with totals and full sections (T13) |
| `13-report-empty-period.jpg` | Report with no requests in the period |
| `14-run-t10-permanent-failure-handlefailure.jpg` to `16-run-t10-evaluatecourse-424-permanent.jpg` | T10: failed step, HTTP 424 and `HandleFailure` |
| `17-run-t9-evaluatecourse-retry-history-503.jpg`, `18-run-t9-evaluatecourse-final-success.jpg` | T9: retry history with the 503 and the successful second attempt |
| `19-la-report-run-history-5min.jpg` | `la-report` runs every five minutes |
| `20-storage-containers.jpg` to `24-notification-failed-notice-reg1011.jpg` | Containers, report blobs, notification blobs and a failure notice |
| `25-event-grid-subscription-overview.jpg`, `26-event-grid-subscription-filters.jpg` | Event Grid subscription and its filters |
| `27-sql-tables-and-row-counts-1.jpg`, `28-sql-tables-and-row-counts-2.jpg` | Database tables and row counts |
| `29-sql-rejection-codes.jpg` | Rejected items in `registration_items` with their codes: `PREREQUISITE_NOT_MET` (T4), `CAPACITY_FULL` (T5), `TIMETABLE_CONFLICT` (T7), `CREDIT_LIMIT_EXCEEDED` (T8) |

## Automated tests

| Suite | Command | Result |
|---|---|---|
| Unit tests | `pytest` | 54 passed |
| Scenario runner | `python tests/e2e/run_scenarios.py` | 16 of 16 checks passed |
| SQL integration tests (SQL Server 2022 container) | `pytest tests/integration -m integration` | 10 passed, the two concurrency tests passed 20 repetitions in a row |
