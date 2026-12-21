-- Adds a newer open semester that has no registration requests, so the scheduled
-- report shows the NO_REQUESTS_IN_PERIOD case. Remove it again with
-- db/test_empty_period_cleanup.sql.

INSERT INTO semesters (semester_id, name, status, start_date, end_date) VALUES
    ('2027-SPRING', N'Spring 2027', 'OPEN', '2027-02-15', '2027-06-04');

INSERT INTO course_sections (course_id, section_id, semester_id, capacity, enrolled_count) VALUES
    ('CENG101', 'A', '2027-SPRING', 40, 0);
