# University Course Registration Workflow (Azure)

SE 4458 Assignment 3, individual submission. A serverless course registration system. A registration request is uploaded as a JSON file, a workflow validates and processes it, and a second workflow produces a periodic summary report.

All student, course and financial data in this repository is fictional.

## Platform note

The assignment is written for AWS (Lambda, Step Functions, EventBridge, S3). This system is built and deployed on Azure instead. The mapping used throughout this document:

| Assignment (AWS) | This project (Azure) |
|---|---|
| Lambda function | Azure Function (Python), 12 functions |
| Step Functions state machine | Logic Apps Consumption workflow |
| Task state | HTTP action calling a function |
| Choice state | Condition action |
| Parallel state | Actions that share the same `runAfter` |
| Map state | For each action |
| Retry / Catch | Action retry policy, Scope with `runAfter` Failed |
| Succeed / Fail | Terminate action with status Succeeded / Failed |
| S3 | Blob Storage |
| EventBridge rule | Event Grid system topic subscription with filters |
| EventBridge Scheduler | Logic Apps Recurrence trigger |
| RDS | Azure SQL Database |
| SQS | Azure Service Bus (only discussed, see question 4) |
| CloudWatch | Log Analytics and Application Insights |

## Overview

1. A file `incoming/<name>.json` is uploaded to Blob Storage.
2. Event Grid emits `BlobCreated`. A filtered subscription forwards only new `.json` blobs of the `incoming` container to the Logic App `la-registration`.
3. The workflow calls the functions in order. It records every course decision in Azure SQL, enrols the approved courses and writes a notification file.
4. The Logic App `la-report` runs every five minutes, builds a summary from SQL and stores it in the `reports` container.

## Repository layout

```
function_app.py         Function App entry point
functions/handlers.py   HTTP entry points, one per function
services/               business rules and use cases
repositories/           SQL access and Blob access
models/                 request model and domain types
core/                   configuration, errors, logging, database connection
workflows/              Logic Apps workflow definitions (JSON)
infra/                  Bicep templates (core resources, workflows, Event Grid)
db/                     schema, sample data, fault injection table
samples/registrations/  sample request files
scripts/                database initialisation, deployment, teardown
tests/                  unit tests and SQL integration tests
docs/                   architecture diagram, test results, evidence
```

## Architecture

![System architecture](docs/architecture.png)

Components:

- Storage account with containers `incoming`, `reports`, `notifications`, `deadletter`.
- Event Grid system topic on the storage account and the subscription `evs-registration-upload`.
- Logic Apps `la-registration` and `la-report`.
- One Function App on the Flex Consumption plan hosting 12 functions.
- Azure SQL Database (serverless, free offer).
- Log Analytics workspace and Application Insights, and diagnostic settings on both Logic Apps.

The Function App is only the hosting package. The twelve functions are separate HTTP endpoints, each with one responsibility, and they never call each other. The workflow is the only thing that connects them.

### Functions

| Function | Responsibility |
|---|---|
| `validate_request` | Reads the uploaded blob, validates the JSON, opens the request in SQL, detects duplicates and conflicts |
| `check_student` | Student exists, status is active, tuition is paid |
| `get_academic_history` | Courses the student has passed |
| `get_current_enrollments` | Enrolments of the student in the semester, with meeting times and credits |
| `evaluate_course` | Prerequisites, completed course, existing enrolment, free capacity for one requested course |
| `resolve_selection` | Chooses which eligible courses fit together (timetable and credit limit) |
| `commit_enrollment` | Enrols one course and updates capacity and credits in one transaction |
| `finalize_request` | Writes the final status of the request and its items |
| `send_notification` | Writes the student notification to the `notifications` container |
| `record_failure` | Marks a request as failed with the failing step, writes a best effort failure notice |
| `build_report` | Calculates the report figures from SQL |
| `store_report` | Stores the report in the `reports` container and records the run |

## Workflows

### Registration workflow (`workflows/la-registration.json`)

![Registration workflow](docs/registration-workflow.png)

Diamonds are Choice states, the ellipse is the Parallel state, and the two steps marked (Map) run once per item. Rounded ends are start and end states, and the dashed arrow is the failure path into `HandleFailure`. Every HTTP action retries four times with exponential backoff before a failure is passed on.

```
Event Grid event
  CheckSubscriptionValidation        Condition: answers the Event Grid handshake, or acknowledges the event with HTTP 200
  MainProcessing (Scope)
    ValidateRequest                  Task
    IsRequestValid                   Choice: invalid file -> Terminate (Succeeded)
    IsDuplicate                      Choice: already done or running -> Terminate (Succeeded)
    CheckStudent  ||  GetAcademicHistory  ||  GetCurrentEnrollments     Parallel
    EvaluateCourses                  Map: For each requested course, concurrency 10
      EvaluateCourse
    ResolveSelection                 Task
    CommitCourses                    Map: For each selected course, concurrency 1
      CommitCourse
    IsStudentEligible                Choice: finalize as processed, or as rejected for the student reason
  HandleFailure (Scope, runs after MainProcessing Failed)
    FindFailedStep, RecordFailure
  FailRun                            Terminate (Failed)
  NotificationScope (runs after MainProcessing Succeeded)
    NotifyStudent
  HandleNotificationFailure          runs after NotificationScope Failed
  Done                               Terminate (Succeeded)
```

Data exchanged between the steps:

- `ValidateRequest` returns the outcome, `registrationId`, `studentId`, `semester` and the list of requested courses with their item numbers.
- The three reads return the eligibility result, the passed course ids and the current enrolments. They are passed to every `EvaluateCourse` call.
- `EvaluateCourse` writes its decision to `registration_items` and returns it. `ResolveSelection` reads the stored decisions from SQL, so the loop does not have to collect results in workflow variables.
- `ResolveSelection` returns the item numbers to enrol, in order. `CommitCourse` receives one item number at a time.
- Later steps receive only identifiers. The state of a request is always read from SQL.

Business rejections (suspended student, unpaid tuition, missing prerequisite and so on) end the run as Succeeded. The request is rejected, which is a valid outcome. Only technical failures end the run as Failed.

Retry and error handling:

- Every HTTP action has a retry policy: exponential, 4 retries, 5 seconds up to 1 minute. Logic Apps retries on HTTP 408, 429 and 5xx.
- A temporary service failure is returned by a function as HTTP 503 and is retried.
- A permanent failure is returned as HTTP 424. This status is not in the retry set, so the action fails at once, `MainProcessing` fails and `HandleFailure` runs. 424 is a convention of this project, chosen only because it is outside the retried status codes.
- `RecordFailure` stores `FAILED` and the name of the failed workflow action in `registration_requests.failed_step`. The run ends as Failed.
- A failed notification does not fail the registration. `HandleNotificationFailure` sets `notification_status = FAILED`, the run still ends as Succeeded and no completed enrolment is repeated.
- A `FAILED` request can be processed again by uploading the same file again. Courses that were already approved are kept (see assumption 10).

Standard or Express: see question 1.

### Report workflow (`workflows/la-report.json`)

A Recurrence trigger (every 5 minutes) calls `build_report` and then `store_report`. A failure ends the run as Failed. The workflow is deployed disabled and enabled only while it is being tested (`scripts/enable-report.ps1`).

The report contains totals (processed, approved, rejected, partially approved, failed, in progress), per section capacity, enrolled, remaining capacity and occupancy percent, the list of full sections, the generation time and a `warnings` list that flags a stored counter that differs from the number of enrolment rows.

### Event trigger (`infra/workflows.bicep`)

The subscription `evs-registration-upload` delivers only:

- event type `Microsoft.Storage.BlobCreated`,
- subjects that start with `/blobServices/default/containers/incoming/blobs/` and end with `.json`,
- `data.api` equal to `PutBlob`, `PutBlockList` or `FlushWithClose`.

A `.txt` file or a blob in any other container does not start a run. Notifications and reports are written to other containers, so the system cannot trigger itself. Delivery is retried 5 times for up to 60 minutes and undelivered events go to the `deadletter` container.

## Database design and selection

Azure SQL Database (relational, serverless tier, free offer). The schema is in `db/schema.sql`, sample data in `db/seed.sql`.

| Table | Content |
|---|---|
| `semesters` | Semester and its state (OPEN or CLOSED) |
| `students` | Status, tuition paid flag, maximum credits |
| `courses`, `course_prerequisites` | Courses, credits and prerequisite relation |
| `academic_history` | Past results per student and course (PASSED, FAILED, WITHDRAWN) |
| `course_sections` | Capacity and enrolled count per section, CHECK constraint `enrolled_count BETWEEN 0 AND capacity` |
| `section_meetings` | Day and minute range of each meeting |
| `student_semester_credits` | Registered credits per student and semester |
| `enrollments` | One row per student, semester and course |
| `registration_requests` | One row per request, status, payload hash, failed step, attempt and duplicate counters, notification status |
| `registration_items` | One row per requested course, evaluation and final decision with the rejection code |
| `report_runs` | One row per stored report |

Capacity (`enrolled_count`) and credits (`registered_credits`) are stored, not computed on every read. Reasons: the last seat and the credit limit are decided by a conditional `UPDATE` on one row, which gives a cheap and safe lock point under concurrency. The values can drift only if someone changes rows by hand, and `enrollments` remains the source of truth: the report recounts from `enrollments` and prints a warning when the stored value differs.

## Business Assumptions and Design Decisions

### 1. What is a valid registration request?

- Ambiguity: the file format and the required content are not specified.
- Decision: a JSON object with `registrationId` (1 to 40 letters, digits or `-`), `studentId` (letters, digits or `-`), `semester` (for example `2026-FALL`) and 1 to 10 `courses`, each with `courseId` (2 to 6 capital letters followed by 3 or 4 digits, as in `SE4458`) and `sectionId`. The example request of the assignment is accepted as it is. The file must be below 64 KB and the semester must exist and be OPEN.
- Reason: a bounded and strict format keeps every later step simple and prevents oversized or malformed input from reaching the database.
- Implementation: `models/request.py` and `validate_request`. An invalid file is stored as a `REJECTED` request with code `INVALID_REQUEST`, using the request id when it can be read and `INVALID-<hash>` otherwise.
- Limitation: unknown extra fields are ignored. A file whose id cannot be read is recorded only under its content hash.

### 2. When is a student eligible?

- Ambiguity: the assignment names eligibility and tuition but does not say which student states block a registration.
- Decision: the student exists, has status `ACTIVE` and tuition is paid. Any other case rejects the whole request with `STUDENT_NOT_FOUND`, `STUDENT_INELIGIBLE` or `TUITION_UNPAID`.
- Reason: these are properties of the student, so they apply to every course in the request.
- Implementation: `check_student`, `rules.student_rejection`, final status written by `finalize_request`.
- Limitation: tuition is a single boolean. Partial payments or payment plans are not modelled.

### 3. What counts as a completed prerequisite?

- Ambiguity: it is not stated which past results count as having completed a prerequisite.
- Decision: a prerequisite is satisfied only by an `academic_history` row with status `PASSED`. `FAILED` and `WITHDRAWN` do not count. A course in the same request or in the current semester does not count either.
- Reason: a prerequisite is about finished and passed work.
- Implementation: `get_academic_history`, `rules.evaluate_course`, rejection code `PREREQUISITE_NOT_MET`.
- Limitation: there are no minimum grades and no co-requisites.

### 4. Can a student register for a course already completed?

- Ambiguity: it is not stated whether a repeat of a passed course is allowed.
- Decision: no. A passed course is rejected with `ALREADY_COMPLETED`. A course the student failed or withdrew from can be taken again. A course the student is already enrolled in this semester is rejected with `ALREADY_ENROLLED`.
- Reason: repeating a passed course has no purpose in this model. Retaking a failed course is normal.
- Implementation: `rules.evaluate_course`.
- Limitation: grade improvement retakes are not supported.

### 5. Can a student register for several sections of the same course?

- Ambiguity: it is not stated whether one course may be held in two sections.
- Decision: no. The first section in the request order is considered. Another section of the same course in the same request is rejected with `DUPLICATE_COURSE_IN_REQUEST`. The enrolment key is student, semester and course, so the database also refuses a second section.
- Reason: one course is taken once per semester.
- Implementation: `rules.select_candidates` and the primary key of `enrollments`.
- Limitation: changing section is not supported.

### 6. What if only some courses are available?

- Ambiguity: the assignment asks whether a request is one operation or a set of independent courses.
- Decision: partial registration. Each course is judged on its own. The request becomes `APPROVED` (all courses approved), `PARTIALLY_APPROVED` (some approved) or `REJECTED` (none approved). Student level failures (assumption 2) reject the whole request.
- Reason: a missing prerequisite on one course should not stop the others, and the assignment requires prerequisite and capacity failures to reject only the affected course.
- Implementation: `registration_items.final_status` per course and `request_verdict`.
- Limitation: a student cannot ask for all or nothing.

### 7. What if two courses in one request have conflicting timetables?

- Ambiguity: it is not stated which of two conflicting courses is kept, or when two meetings overlap.
- Decision: two sections conflict when they meet on the same day and their minute ranges overlap. A class that starts exactly when another ends is not a conflict. The course that appears earlier in the request is kept and the later one is rejected with `TIMETABLE_CONFLICT`. Courses the student is already enrolled in are checked as well.
- Reason: the request order is the only priority information the student gives.
- Implementation: `meetings_conflict`, `select_candidates`, and a second check inside the `commit_enrollment` transaction.
- Limitation: the order of the request is the only priority. There is no search for the combination that fits the most courses.

### 8. How are courses chosen when the credit limit is exceeded?

- Ambiguity: it is not stated which courses are dropped when the requested credits do not fit.
- Decision: courses are taken in request order and each is added only if the total stays within `students.max_credits` (default 30). A course that does not fit is rejected with `CREDIT_LIMIT_EXCEEDED`, and a later, smaller course may still fit.
- Reason: simple, predictable and consistent with the order based priority of assumption 7.
- Implementation: `select_candidates` decides, `commit_enrollment` enforces with a conditional update of `student_semester_credits`.
- Limitation: greedy selection may not give the largest possible credit total.

### 9. When is capacity updated?

- Ambiguity: the moment at which a seat is taken is not specified.
- Decision: only when the enrolment is committed, never during evaluation. `evaluate_course` reads capacity only to reject full sections early. The real decision is the conditional update `enrolled_count = enrolled_count + 1 WHERE enrolled_count < capacity` inside the commit transaction.
- Reason: reserving a seat during evaluation would hold seats for requests that are later rejected.
- Implementation: `SqlRegistrationRepository.commit_course`.
- Limitation: a course may pass evaluation and still be rejected with `CAPACITY_FULL` at commit time when another request took the last seat first.

### 10. How are duplicate registration requests identified?

- Ambiguity: it is not stated what makes two requests the same, or what happens to a retry of a failed one.
- Decision: `registrationId` is the idempotency key, together with a hash of the canonical content of the request.
  - Same id, same content, request completed: ignored, `duplicate_count` is increased.
  - Same id, same content, request still running: ignored.
  - Same id, same content, request `FAILED`: processed again, `attempt_count` is increased, approved courses are kept.
  - Same id, different content: rejected with `REGISTRATION_ID_CONFLICT`.
- Reason: the same file is often delivered twice (re-upload, event redelivery). A different request must not reuse an id silently.
- Implementation: `open_request` (insert with `UPDLOCK, HOLDLOCK` guard) and the unique `enrollments` key.
- Limitation: a student who submits the same courses under two different ids is not detected as a duplicate. The second request is rejected by `ALREADY_ENROLLED`.

### 11. What if registration succeeds but the notification fails?

- Ambiguity: the registration and the notification are separate steps and either one can fail.
- Decision: the registration stays valid. The notification failure is recorded (`notification_status = FAILED`), the run ends as Succeeded and nothing is repeated.
- Reason: the assignment requires that a notification failure does not repeat completed registrations.
- Implementation: `NotificationScope` and `HandleNotificationFailure` in the workflow, separate from `MainProcessing`. The notification is a file in the `notifications` container (simulated).
- Limitation: there is no automatic resend. A request with `FAILED` notification status has to be found in SQL. A retry of the notification step can deliver the same file twice (at least once).

### 12. What if several students register for the same section at the same time?

- Ambiguity: independent function instances can compete for the last seat at the same moment.
- Decision: the database decides. The capacity update is conditional, so exactly one of two simultaneous requests gets the last seat and the other gets `CAPACITY_FULL`. The CHECK constraint is a second barrier.
- Reason: locking in application code does not work across independent function instances.
- Implementation: `commit_course`, tested by `test_two_students_race_for_the_last_seat` and `test_database_refuses_overbooking_even_without_the_application` against SQL Server.
- Limitation: lock waits can add latency under very high contention on one section (see question 4).

### 13. What period does the scheduled report cover?

- Ambiguity: the reporting period and the semester to report on are not specified.
- Decision: cumulative, from the start of the open semester until the scheduled time. The report blob name contains the scheduled time, so a repeated run for the same time overwrites the same blob and does not create a second one.
- Reason: registration progress and remaining capacity are most useful as a running total.
- Implementation: `build_report`, `report_blob_name`.
- Counting: `processed` is approved plus partially approved plus rejected. `failed` and `inProgress` are listed separately. Invalid files whose semester cannot be read are counted in the open semester by their received time.
- Limitation: the report does not show what changed since the previous run.

### 14. What if no requests were processed in the period?

- Ambiguity: a report with nothing to count could be skipped or produced.
- Decision: a report is still produced. All totals are 0, every section shows its enrolled count and occupancy, and `note` is `NO_REQUESTS_IN_PERIOD`.
- Reason: an empty report tells the operator the system is alive and idle.
- Implementation: `build_report`.
- Limitation: the note is only a flag in the report file. Nobody is alerted, and an idle period and a broken upload path look the same in the report.

### Additional decisions

- **Per course versus single operation.** Enrolment is committed per course, each in its own transaction. A technical failure on the second course leaves the first one committed. The request is then `FAILED`, and uploading the same file again finishes the remaining courses without enrolling the first course again. A single transaction for the whole request would give all or nothing, but it would hold locks on every requested section for the whole request.
- **Concurrent requests of one student.** `commit_course` locks the student's credit row first, then the section row, then writes the enrolment, always in that order. Two requests of the same student are serialised by the credit row, so their total cannot exceed the limit.
- **Test failures.** Failures for T9 and T10 are injected on purpose, see the next section.

## Fault injection for T9 and T10

A real temporary or permanent failure of Azure SQL cannot be triggered on demand, so the two failure scenarios use an explicit test mechanism.

- It is off by default (`ENABLE_FAULT_INJECTION=false`).
- When on, the repository checks the table `fault_injection` (created by `db/fault_injection.sql`, kept out of the business schema) before a database call of a named function for a named registration.
- Mode `TRANSIENT_ONCE` raises an error that looks like a SQL connectivity error (code 40613). It is turned into HTTP 503 by the same error translation that handles real driver errors, so Logic Apps retries and the next call succeeds.
- Mode `PERMANENT` raises an error that looks like a missing object (code 208). It is turned into HTTP 424 and keeps failing, so the workflow goes straight to `HandleFailure`.
- `record_failure` is not affected by injection, so the failure handler keeps working while a fault is active.

The faults are induced on purpose. The error handling that reacts to them (translation, retry, catch, recording the failed step) is the real one.

To run T9 or T10 on Azure:

1. Switch the hook on: `az functionapp config appsettings set --resource-group rg-se4458-a3 --name <function app> --settings ENABLE_FAULT_INJECTION=true`
2. Insert a row for the request, for example in the Query editor of the SQL database:
   `INSERT INTO fault_injection (registration_id, function_name, mode, remaining) VALUES ('REG-1010', 'evaluate_course', 'TRANSIENT_ONCE', 1);` for T9, and the same with `'REG-1011'` and `'PERMANENT'` for T10.
3. Upload `reg-1010.json` or `reg-1011.json` and read the run history.
4. Switch the hook off again (`ENABLE_FAULT_INJECTION=false`) and run `DELETE FROM fault_injection;`.

## Test scenarios

All scenarios T1 to T13 and the extra checks were run on the deployed Azure system (Sweden Central, resource group `rg-se4458-a3`). `docs/TEST_RESULTS.md` lists input file, expected result and actual result for each of them, and indexes the portal screenshots in `docs/evidence/`. The sample files are in `samples/registrations/`. The automated tests below are an additional check of the service layer and the database on a local SQL Server. Automated tests:

```
pytest                                   # unit tests, no services needed
pytest tests/integration -m integration  # needs SQL_CONNECTION_STRING pointing at a SQL Server
```

## Deployment and configuration

Prerequisites: Azure CLI (with the `logic` extension, `az extension add --name logic`), Azure Functions Core Tools, Python 3.12, PowerShell, an Azure subscription.

```
az login
./scripts/deploy.ps1 -ResourceGroup rg-se4458-a3
```

The script asks for the SQL administrator password (it is not stored anywhere), then:

1. creates the resource group and deploys `infra/main.bicep` (storage, SQL, Function App, monitoring, Event Grid system topic),
2. loads `db/schema.sql`, `db/seed.sql` and the test-only `db/fault_injection.sql`,
3. publishes the function code,
4. reads the function key and deploys `infra/workflows.bicep` (Logic Apps, event subscription).

Start a test:

```
./scripts/upload-samples.ps1 -StorageAccount <name> -Files reg-1001.json
./scripts/enable-report.ps1                       # starts the 5 minute report
./scripts/enable-report.ps1 -State Disabled       # stops it
./scripts/teardown.ps1 -DeleteResourceGroup       # removes everything
```

Settings of the Function App (set by the Bicep template, none of them are in the repository):

| Setting | Purpose |
|---|---|
| `SQL_CONNECTION_STRING` | Azure SQL connection |
| `STORAGE_ACCOUNT_URL` | Blob endpoint, accessed with the managed identity of the Function App |
| `ENABLE_FAULT_INJECTION` | `true` only during T9 and T10 |

Local development: copy `local.settings.sample.json` to `local.settings.json`, start a SQL Server container, run `python scripts/init_db.py --reset --fault-table` and `pytest`.

## Monitoring

- Logic Apps run history shows every action, its status, the number of retries and the response of the failed call.
- `registration_requests` records the final status, `failed_step`, `attempt_count`, `duplicate_count` and `notification_status` of every request.
- Functions write one JSON log line per call (`function_ok` and `function_error`) with the function name, registration id and error type. They are queryable in Application Insights.
- Diagnostic settings send the Logic Apps runtime logs to Log Analytics.

## Architecture and scalability questions

### 1. Standard or Express workflow?

The closest Azure equivalent of a Standard Step Functions workflow is a stateful Logic Apps workflow, and that is what the Consumption plan offers. A run keeps its full history, which is what monitoring needs here: every action, retry and failure can be inspected afterwards. A registration run takes seconds to minutes (it may include retry waits of up to a minute), is triggered by a file upload and must not lose a step, which fits a durable, stateful workflow. Stateless workflows (the Express equivalent) exist only in the Logic Apps Standard hosting plan, which has a fixed monthly cost. For a low volume, that is the more expensive choice. For tens of thousands of short runs a stateless workflow would be cheaper per run, but its history is not kept, so failures would be harder to explain.

### 2. Why Azure SQL, and what happens with more concurrent functions?

The data is relational (students, courses, prerequisites, sections, enrolments) and the important rules are cross-row consistency: a seat count that never goes above capacity, and credits that never go above a limit. Conditional updates, constraints and transactions give that directly. A key-value store would need extra work to get the same guarantees. Under more concurrent function instances, correctness does not change, because every decision is made by the database and not in function memory. What does grow is the number of connections and lock waits. The Function App is limited to 10 instances, the evaluation loop to 10 parallel calls and the commit loop to one call at a time per run. The registration trigger itself has no limit on parallel runs (see question 4). These limits protect the small serverless database. For more load the database tier would be raised and a connection pool or queue (question 4) would be put in front of it.

### 3. What runs in parallel, what in sequence?

- Parallel: `check_student`, `get_academic_history` and `get_current_enrollments` only read, and none needs the output of another. `evaluate_course` for the different requested courses is also parallel (concurrency 10), because each evaluation reads shared data and writes only its own `registration_items` row.
- Sequential: `validate_request` comes first because it creates the request and decides whether to continue. `resolve_selection` needs every evaluation, since timetable and credit decisions compare courses with each other. `commit_enrollment` runs one course at a time, in the order chosen, because every commit changes the credit total and the section count that the next one depends on. `finalize_request` needs all commits. The notification needs the final result.

### 4. 50,000 requests in ten minutes?

That is about 83 requests per second, each producing about 22 workflow actions and about 10 function calls. The bottlenecks in this implementation, in the order they would appear:

1. The trigger of `la-registration` has no limit on parallel runs. Logic Apps does not accept a concurrency limit on a Request trigger when the workflow has a synchronous Response action, and that action is needed to answer the Event Grid validation handshake. Runs start as events arrive, so the pressure moves to the platform throttling limits, the Function App and the database. Throttled deliveries are retried by Event Grid and may be dead-lettered after 60 minutes. The workflow answers every storage event with HTTP 200 before processing starts, so a long run does not make Event Grid time out and redeliver the same event.
2. Logic Apps action throughput and the cost of about 1.1 million actions (about 27.50 USD at the prices in the cost analysis below).
3. Function App scaling (maximum 10 instances here) and cold starts.
4. The database: lock contention on popular sections, and the connection and compute limit of the free serverless tier.

An Azure Service Bus queue (the equivalent of Amazon SQS) between the upload and the workflow would smooth this: the Event Grid event is written to a queue, and the workflow consumes at a controlled rate. A dead-letter queue would hold poison messages, message sessions keyed by student id would keep one student's requests in order, and the queue length would be a signal to scale. Requests would wait instead of failing or overloading the database. This is not implemented, as allowed by the assignment.

### 5. Last seat and credit limit

- Last seat: two requests for the same section both pass evaluation, because the seat is still free. At commit time each runs `UPDATE course_sections SET enrolled_count = enrolled_count + 1 WHERE ... AND enrolled_count < capacity`. SQL Server serialises the two updates on that row. The first one changes one row. The second finds the condition false, changes no row and the course is rejected with `CAPACITY_FULL` and the transaction is rolled back. The CHECK constraint `enrolled_count <= capacity` would refuse an overbooking even from code that skipped the condition. This is tested with two threads against SQL Server (`test_two_students_race_for_the_last_seat`).
- Credit limit: two requests of one student each fit alone but not together. The commit starts by locking the student's row in `student_semester_credits` and updating it only `WHERE registered_credits + @credits <= @max`. The second request waits for the first, then sees the new total and its course is rejected with `CREDIT_LIMIT_EXCEEDED`. Tested by `test_parallel_requests_of_one_student_cannot_exceed_the_credit_limit`.

## Known limitations

- The fault injection hook exists in the production code. It is off by default and has no effect unless a row is present in `fault_injection`.
- A request is not atomic across courses. After a technical failure, earlier courses stay enrolled until the same file is uploaded again.
- Notifications are at least once and simulated by a file. There is no outbox and no automatic resend.
- The 12 functions share one Function App, so they share deployment, settings and scaling.
- `la-registration` has no limit on parallel runs (see question 4). The load is bounded only by the Function App maximum of 10 instances and the database.
- The HTTP actions authenticate with a function key (stored as a secure workflow parameter, hidden from run history inputs) and not with managed identity or network isolation.
- The SQL connection string is an application setting and not a Key Vault reference. The SQL server allows Azure services at network level.
- A request stuck in `PROCESSING` (for example after a platform crash) has no timeout. Its duplicates are ignored until it is repaired by hand.
- Request priority is only the order of courses in the file. Selection is greedy.
- No scale design for 50,000 requests, only the explanation in question 4.
- Only the Consumption plan was used, so there is no stateless (Express like) workflow and no private networking.

## Cost analysis

Prices are the list prices of the Azure Retail Prices API for Sweden Central in USD (December 2026). The Functions free grants are applied. The free first tier of Logic Apps actions is not subtracted, so the Logic Apps figures are upper bounds.

Unit prices used:

| Meter | Price |
|---|---|
| Logic Apps Consumption, built-in actions (HTTP, Condition, For each, Scope, Terminate, trigger) | first 4,000 actions free, then 0.000025 per action |
| Logic Apps Consumption, data retention | 0.12 per GB per month |
| Functions Flex Consumption, on demand executions | first 250,000 free, then 0.40 per million |
| Functions Flex Consumption, on demand execution time | first 100,000 GB-s free, then 0.000026 per GB-s |

Estimated usage and cost for the demonstration (about 20 registration runs, the report enabled for about 30 minutes):

| Item | Estimated quantity | Estimated cost (USD) |
|---|---|---|
| Logic Apps registration, about 22 actions per run | 440 actions | 0.011 |
| Logic Apps report, 5 actions per run, every 5 minutes | 30 actions | 0.001 |
| Logic Apps retry executions (T9, T10) | about 40 actions | 0.001 |
| Functions, about 10 calls per run | about 250 executions, inside the free grant | 0 |
| Azure SQL (serverless, free offer, auto-pause) | inside the monthly free limit | 0 |
| Event Grid, Blob Storage, Log Analytics | a few hundred operations and a few MB | close to 0 |
| Total | | about 0.013 plus a few cents of storage and logs |

Other cases, using the same prices:

- Report left running for a month: 288 runs a day with 5 actions each is 43,200 actions, about 1.08 USD (about 0.98 USD after the free first 4,000 actions). `scripts/teardown.ps1` disables it.
- 50,000 requests in one burst (question 4): about 1.1 million actions, about 27.50 USD for the workflow, plus function time beyond the free grants.
- The Logic Apps Standard plan was not used. It bills vCPU and memory per hour whether or not any run happens, so it costs more at this volume.

Actual cost of the demonstration (Azure Cost Management, resource group `rg-se4458-a3`, December 2026): less than 0.01 USD.

## Security notes

- No password, key or connection string is in the repository. The SQL password is typed at deployment, the function key is read from Azure during deployment and the Event Grid callback URL is created by Bicep.
- All data is fictional.
- The scheduled report is disabled and the resource group is deleted after the demonstration.
