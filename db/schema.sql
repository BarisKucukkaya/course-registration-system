-- Course registration schema (Azure SQL / SQL Server, T-SQL)
-- Run once on an empty database. Sample data lives in seed.sql.

CREATE TABLE semesters (
    semester_id  VARCHAR(16)  NOT NULL PRIMARY KEY,
    name         NVARCHAR(60) NOT NULL,
    status       VARCHAR(10)  NOT NULL CHECK (status IN ('OPEN', 'CLOSED')),
    start_date   DATE         NOT NULL,
    end_date     DATE         NOT NULL
);

CREATE TABLE students (
    student_id   VARCHAR(20)   NOT NULL PRIMARY KEY,
    full_name    NVARCHAR(100) NOT NULL,
    email        NVARCHAR(200) NOT NULL,
    status       VARCHAR(12)   NOT NULL CHECK (status IN ('ACTIVE', 'SUSPENDED', 'INACTIVE', 'GRADUATED')),
    tuition_paid BIT           NOT NULL,
    max_credits  SMALLINT      NOT NULL DEFAULT 30 CHECK (max_credits > 0)
);

CREATE TABLE courses (
    course_id VARCHAR(12)   NOT NULL PRIMARY KEY,
    title     NVARCHAR(120) NOT NULL,
    credits   TINYINT       NOT NULL CHECK (credits > 0)
);

CREATE TABLE course_prerequisites (
    course_id              VARCHAR(12) NOT NULL REFERENCES courses(course_id),
    prerequisite_course_id VARCHAR(12) NOT NULL REFERENCES courses(course_id),
    PRIMARY KEY (course_id, prerequisite_course_id),
    CHECK (course_id <> prerequisite_course_id)
);

CREATE TABLE academic_history (
    student_id  VARCHAR(20) NOT NULL REFERENCES students(student_id),
    course_id   VARCHAR(12) NOT NULL REFERENCES courses(course_id),
    semester_id VARCHAR(16) NOT NULL REFERENCES semesters(semester_id),
    status      VARCHAR(10) NOT NULL CHECK (status IN ('PASSED', 'FAILED', 'WITHDRAWN')),
    grade       VARCHAR(2)  NULL,
    PRIMARY KEY (student_id, course_id, semester_id)
);

CREATE TABLE course_sections (
    course_id      VARCHAR(12) NOT NULL REFERENCES courses(course_id),
    section_id     VARCHAR(8)  NOT NULL,
    semester_id    VARCHAR(16) NOT NULL REFERENCES semesters(semester_id),
    capacity       SMALLINT    NOT NULL CHECK (capacity >= 0),
    enrolled_count SMALLINT    NOT NULL DEFAULT 0,
    PRIMARY KEY (course_id, section_id, semester_id),
    CONSTRAINT ck_section_not_overbooked CHECK (enrolled_count BETWEEN 0 AND capacity)
);

CREATE TABLE section_meetings (
    course_id    VARCHAR(12) NOT NULL,
    section_id   VARCHAR(8)  NOT NULL,
    semester_id  VARCHAR(16) NOT NULL,
    day_of_week  TINYINT     NOT NULL CHECK (day_of_week BETWEEN 1 AND 7),
    start_minute SMALLINT    NOT NULL,  -- minutes after midnight
    end_minute   SMALLINT    NOT NULL,
    CHECK (end_minute > start_minute),
    PRIMARY KEY (course_id, section_id, semester_id, day_of_week, start_minute),
    FOREIGN KEY (course_id, section_id, semester_id)
        REFERENCES course_sections(course_id, section_id, semester_id)
);

CREATE TABLE student_semester_credits (
    student_id         VARCHAR(20) NOT NULL REFERENCES students(student_id),
    semester_id        VARCHAR(16) NOT NULL REFERENCES semesters(semester_id),
    registered_credits SMALLINT    NOT NULL DEFAULT 0 CHECK (registered_credits >= 0),
    PRIMARY KEY (student_id, semester_id)
);

CREATE TABLE enrollments (
    student_id      VARCHAR(20) NOT NULL REFERENCES students(student_id),
    semester_id     VARCHAR(16) NOT NULL,
    course_id       VARCHAR(12) NOT NULL,
    section_id      VARCHAR(8)  NOT NULL,
    registration_id VARCHAR(40) NOT NULL,
    enrolled_at     DATETIME2   NOT NULL DEFAULT SYSUTCDATETIME(),
    -- a student cannot hold the same course twice in one semester
    PRIMARY KEY (student_id, semester_id, course_id),
    FOREIGN KEY (course_id, section_id, semester_id)
        REFERENCES course_sections(course_id, section_id, semester_id)
);

CREATE TABLE registration_requests (
    registration_id     VARCHAR(40)  NOT NULL PRIMARY KEY,
    student_id          VARCHAR(20)  NULL,
    semester_id         VARCHAR(16)  NULL,
    status              VARCHAR(20)  NOT NULL CHECK (status IN
                        ('RECEIVED', 'PROCESSING', 'APPROVED', 'PARTIALLY_APPROVED', 'REJECTED', 'FAILED')),
    rejection_code      VARCHAR(40)  NULL,
    payload_hash        CHAR(64)     NOT NULL,
    source_blob         NVARCHAR(400) NOT NULL,
    received_at         DATETIME2    NOT NULL DEFAULT SYSUTCDATETIME(),
    processed_at        DATETIME2    NULL,
    failed_step         VARCHAR(60)  NULL,
    attempt_count       TINYINT      NOT NULL DEFAULT 1,
    duplicate_count     INT          NOT NULL DEFAULT 0,
    notification_status VARCHAR(12)  NOT NULL DEFAULT 'PENDING'
                        CHECK (notification_status IN ('PENDING', 'SENT', 'FAILED', 'NOT_REQUIRED')),
    workflow_run_id     VARCHAR(80)  NULL
);

CREATE TABLE registration_items (
    registration_id VARCHAR(40) NOT NULL REFERENCES registration_requests(registration_id),
    item_no         SMALLINT    NOT NULL,  -- position in the request, also the priority order
    course_id       VARCHAR(12) NOT NULL,
    section_id      VARCHAR(8)  NOT NULL,
    credits         TINYINT     NULL,
    eval_status     VARCHAR(10) NOT NULL DEFAULT 'PENDING' CHECK (eval_status IN ('PENDING', 'ELIGIBLE', 'REJECTED')),
    final_status    VARCHAR(10) NULL CHECK (final_status IN ('APPROVED', 'REJECTED')),
    rejection_code  VARCHAR(40) NULL,
    PRIMARY KEY (registration_id, item_no)
);

CREATE TABLE report_runs (
    report_run_id INT IDENTITY(1, 1) PRIMARY KEY,
    semester_id   VARCHAR(16)   NOT NULL REFERENCES semesters(semester_id),
    blob_name     NVARCHAR(300) NOT NULL UNIQUE,
    generated_at  DATETIME2     NOT NULL DEFAULT SYSUTCDATETIME()
);

CREATE INDEX ix_enrollments_section ON enrollments (course_id, section_id, semester_id);
CREATE INDEX ix_requests_status ON registration_requests (status);
