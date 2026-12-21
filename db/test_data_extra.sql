-- Extra fictional data for the Azure test runs of the concurrency, credit limit and
-- notification failure scenarios. It is not part of db/seed.sql.

INSERT INTO students (student_id, full_name, email, status, tuition_paid, max_credits) VALUES
    ('S1012', N'Lale Gunes',   'lale.gunes@example.edu',   'ACTIVE', 1, 30),
    ('S1013', N'Mert Polat',   'mert.polat@example.edu',   'ACTIVE', 1, 30),
    ('S1014', N'Nehir Basar',  'nehir.basar@example.edu',  'ACTIVE', 1, 30),
    ('S1015', N'Onur Erdem',   'onur.erdem@example.edu',   'ACTIVE', 1, 30),
    ('S1016', N'Pinar Sezer',  'pinar.sezer@example.edu',  'ACTIVE', 1, 8),
    ('S1017', N'Riza Tekin',   'riza.tekin@example.edu',   'ACTIVE', 1, 30);

INSERT INTO courses (course_id, title, credits) VALUES
    ('CENG420', N'Special Topics', 3);

INSERT INTO course_sections (course_id, section_id, semester_id, capacity, enrolled_count) VALUES
    ('CENG420', 'A', '2026-FALL', 1, 0);

INSERT INTO section_meetings (course_id, section_id, semester_id, day_of_week, start_minute, end_minute) VALUES
    ('CENG420', 'A', '2026-FALL', 3, 900, 1020);   -- Wed 15:00-17:00
