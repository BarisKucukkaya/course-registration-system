-- Fictional sample data for the course registration system.
-- Student numbers, names and e-mail addresses are invented.

INSERT INTO semesters (semester_id, name, status, start_date, end_date) VALUES
    ('2025-FALL',   N'Fall 2025',   'CLOSED', '2025-09-15', '2026-01-23'),
    ('2026-SPRING', N'Spring 2026', 'CLOSED', '2026-02-16', '2026-06-05'),
    ('2026-FALL',   N'Fall 2026',   'OPEN',   '2026-09-14', '2027-01-22');

INSERT INTO students (student_id, full_name, email, status, tuition_paid, max_credits) VALUES
    ('S1001', N'Ada Yilmaz',    'ada.yilmaz@example.edu',    'ACTIVE',    1, 30),
    ('S1002', N'Berk Demir',    'berk.demir@example.edu',    'ACTIVE',    1, 30),
    ('S1003', N'Ceren Kaya',    'ceren.kaya@example.edu',    'SUSPENDED', 1, 30),
    ('S1004', N'Deniz Arslan',  'deniz.arslan@example.edu',  'ACTIVE',    0, 30),
    ('S1005', N'Emre Sahin',    'emre.sahin@example.edu',    'ACTIVE',    1, 12),
    ('S1006', N'Fulya Aydin',   'fulya.aydin@example.edu',   'ACTIVE',    1, 30),
    ('S1007', N'Gokhan Celik',  'gokhan.celik@example.edu',  'ACTIVE',    1, 30),
    ('S1008', N'Hale Ozturk',   'hale.ozturk@example.edu',   'ACTIVE',    1, 30),
    ('S1009', N'Ilker Koc',     'ilker.koc@example.edu',     'GRADUATED', 1, 30),
    ('S1010', N'Jale Tuna',     'jale.tuna@example.edu',     'ACTIVE',    1, 30),
    ('S1011', N'Kerem Ak',      'kerem.ak@example.edu',      'ACTIVE',    1, 30);

INSERT INTO courses (course_id, title, credits) VALUES
    ('CENG101', N'Introduction to Programming', 4),
    ('CENG102', N'Data Structures',             4),
    ('CENG201', N'Algorithms',                  4),
    ('CENG210', N'Database Systems',            3),
    ('CENG305', N'Cloud Computing',             3),
    ('CENG399', N'Engineering Seminar',         2),
    ('MATH101', N'Calculus I',                  4),
    ('MATH102', N'Calculus II',                 4),
    ('PHYS101', N'General Physics',             3),
    ('ENGL101', N'Academic English',            3);

INSERT INTO course_prerequisites (course_id, prerequisite_course_id) VALUES
    ('CENG102', 'CENG101'),
    ('CENG201', 'CENG102'),
    ('CENG210', 'CENG102'),
    ('CENG305', 'CENG210'),
    ('MATH102', 'MATH101');

INSERT INTO academic_history (student_id, course_id, semester_id, status, grade) VALUES
    ('S1001', 'CENG101', '2025-FALL',   'PASSED', 'BB'),
    ('S1001', 'MATH101', '2025-FALL',   'PASSED', 'CB'),
    ('S1001', 'ENGL101', '2025-FALL',   'FAILED', 'FF'),
    ('S1002', 'CENG101', '2025-FALL',   'PASSED', 'AA'),
    ('S1002', 'MATH101', '2025-FALL',   'PASSED', 'BA'),
    ('S1002', 'CENG102', '2026-SPRING', 'PASSED', 'BB'),
    ('S1005', 'CENG101', '2025-FALL',   'PASSED', 'CC'),
    ('S1005', 'MATH101', '2025-FALL',   'PASSED', 'CC'),
    ('S1006', 'CENG101', '2025-FALL',   'PASSED', 'BB'),
    ('S1007', 'CENG101', '2025-FALL',   'PASSED', 'BB'),
    ('S1008', 'CENG101', '2025-FALL',   'PASSED', 'DC'),
    ('S1010', 'CENG101', '2025-FALL',   'PASSED', 'BB'),
    ('S1011', 'CENG101', '2025-FALL',   'PASSED', 'CB');

-- Fall 2026 sections. PHYS101-A is already full and CENG399-A has a single seat left.
INSERT INTO course_sections (course_id, section_id, semester_id, capacity, enrolled_count) VALUES
    ('CENG101', 'A', '2026-FALL', 40, 0),
    ('CENG102', 'A', '2026-FALL', 30, 0),
    ('CENG201', 'A', '2026-FALL', 25, 0),
    ('CENG210', 'A', '2026-FALL', 30, 0),
    ('CENG305', 'A', '2026-FALL', 20, 0),
    ('CENG399', 'A', '2026-FALL',  1, 0),
    ('MATH101', 'A', '2026-FALL', 60, 0),
    ('MATH102', 'A', '2026-FALL', 40, 0),
    ('PHYS101', 'A', '2026-FALL',  1, 1),
    ('ENGL101', 'A', '2026-FALL', 50, 0);

-- Times are minutes after midnight; day 1 is Monday.
INSERT INTO section_meetings (course_id, section_id, semester_id, day_of_week, start_minute, end_minute) VALUES
    ('CENG101', 'A', '2026-FALL', 1, 780, 900),   -- Mon 13:00-15:00
    ('CENG101', 'A', '2026-FALL', 3, 780, 840),   -- Wed 13:00-14:00
    ('CENG102', 'A', '2026-FALL', 1, 540, 660),   -- Mon 09:00-11:00
    ('CENG102', 'A', '2026-FALL', 3, 540, 600),   -- Wed 09:00-10:00
    ('CENG201', 'A', '2026-FALL', 2, 540, 660),   -- Tue 09:00-11:00
    ('CENG210', 'A', '2026-FALL', 1, 600, 720),   -- Mon 10:00-12:00 (overlaps CENG102-A)
    ('CENG305', 'A', '2026-FALL', 4, 780, 900),   -- Thu 13:00-15:00
    ('CENG399', 'A', '2026-FALL', 5, 780, 900),   -- Fri 13:00-15:00
    ('MATH101', 'A', '2026-FALL', 2, 780, 900),   -- Tue 13:00-15:00
    ('MATH102', 'A', '2026-FALL', 2, 840, 960),   -- Tue 14:00-16:00 (overlaps MATH101-A)
    ('PHYS101', 'A', '2026-FALL', 4, 540, 660),   -- Thu 09:00-11:00
    ('ENGL101', 'A', '2026-FALL', 1, 660, 780);   -- Mon 11:00-13:00 (overlaps CENG210-A, follows CENG102-A)

-- One student already holds the only PHYS101 seat; counters are kept in step with enrollments.
INSERT INTO enrollments (student_id, semester_id, course_id, section_id, registration_id) VALUES
    ('S1008', '2026-FALL', 'PHYS101', 'A', 'SEED-0001');

INSERT INTO student_semester_credits (student_id, semester_id, registered_credits) VALUES
    ('S1008', '2026-FALL', 3);
