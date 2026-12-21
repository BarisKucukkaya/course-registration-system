"""Connection handling and translation of driver errors into service errors."""

import re

from core.config import sql_connection_string
from core.errors import PermanentError, ServiceError, TransientError

# SQL Server / Azure SQL error numbers that are worth retrying:
# deadlock victim, command timeout, database paused or starting, throttling,
# connection resets.
TRANSIENT_SQL_CODES = {
    1205, -2, 4060, 10053, 10054, 10060, 10928, 10929,
    40197, 40501, 40613, 49918, 49919, 49920,
}
# Login timeout in seconds. A paused serverless database needs up to a minute to resume.
LOGIN_TIMEOUT_SECONDS = 60

_TRANSIENT_TEXT = (
    "timeout", "timed out", "deadlock", "connection reset", "connection is closed",
    "communication link failure", "database is not currently available",
    "server is busy", "temporarily unavailable",
)


def connect():
    """Open a connection with autocommit off.

    mssql-python is used first. If it is missing or cannot load its ODBC driver
    on this machine, pyodbc with an installed Microsoft ODBC driver is used.
    """
    conn_str = sql_connection_string()
    try:
        import mssql_python
    except ImportError:
        return _connect_pyodbc(conn_str)
    try:
        return _open(mssql_python.connect, conn_str)
    except PermanentError as exc:
        if "odbc driver" not in str(exc).lower():
            raise
        return _connect_pyodbc(conn_str)


def _connect_pyodbc(conn_str):
    try:
        import pyodbc
    except ImportError as exc:
        raise PermanentError("pyodbc is not installed and mssql-python could not load its driver") from exc
    if "driver=" not in conn_str.lower().replace(" ", ""):
        installed = pyodbc.drivers()
        for name in ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server"):
            if name in installed:
                conn_str = f"Driver={{{name}}};{conn_str}"
                break
        else:
            raise PermanentError("no Microsoft ODBC Driver 17 or 18 for SQL Server is installed")
    return _open(pyodbc.connect, conn_str)


def _open(factory, conn_str):
    try:
        conn = factory(conn_str, timeout=LOGIN_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 - classified below
        raise translate_db_error(exc, "connect") from exc
    try:
        conn.autocommit = False
    except Exception:  # noqa: BLE001
        pass
    return conn


def _error_codes(exc):
    codes = set()
    for arg in getattr(exc, "args", ()):
        if isinstance(arg, int):
            codes.add(arg)
        elif isinstance(arg, str):
            codes.update(int(m) for m in re.findall(r"\((-?\d{2,5})\)", arg))
            codes.update(int(m) for m in re.findall(r"Msg (-?\d{2,5})", arg))
    return codes


def is_transient(exc):
    if _error_codes(exc) & TRANSIENT_SQL_CODES:
        return True
    text = str(exc).lower()
    return any(fragment in text for fragment in _TRANSIENT_TEXT)


def translate_db_error(exc, step=None):
    """Map a driver exception to TransientError or PermanentError."""
    if isinstance(exc, ServiceError):
        return exc
    if is_transient(exc):
        return TransientError(f"transient database error: {exc}", step)
    return PermanentError(f"database error: {exc}", step)
