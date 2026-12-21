"""Create the schema and load the sample data.

Usage:
    python scripts/init_db.py            # create tables and load seed.sql
    python scripts/init_db.py --reset    # drop everything first
    python scripts/init_db.py --no-seed  # schema only

Reads SQL_CONNECTION_STRING from the environment.
"""

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.db import connect  # noqa: E402

TABLES = [
    "fault_injection", "report_runs", "registration_items", "registration_requests", "enrollments",
    "student_semester_credits", "section_meetings", "course_sections", "academic_history",
    "course_prerequisites", "courses", "students", "semesters",
]


def run_script(conn, name):
    text = (ROOT / "db" / name).read_text(encoding="utf-8")
    cur = conn.cursor()
    cur.execute(text)
    conn.commit()
    print(f"ran db/{name}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="drop all tables first")
    parser.add_argument("--no-seed", action="store_true", help="do not load sample data")
    parser.add_argument("--fault-table", action="store_true", help="also create the test-only fault_injection table")
    args = parser.parse_args()

    if not os.environ.get("SQL_CONNECTION_STRING"):
        sys.exit("SQL_CONNECTION_STRING is not set")

    conn = connect()
    try:
        if args.reset:
            cur = conn.cursor()
            for table in TABLES:
                cur.execute(f"IF OBJECT_ID('{table}', 'U') IS NOT NULL DROP TABLE {table}")
            conn.commit()
            print("dropped existing tables")
        run_script(conn, "schema.sql")
        if not args.no_seed:
            run_script(conn, "seed.sql")
        if args.fault_table:
            run_script(conn, "fault_injection.sql")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
