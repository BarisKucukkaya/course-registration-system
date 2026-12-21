import os


def get_setting(name, default=None):
    return os.environ.get(name, default)


def sql_connection_string():
    value = get_setting("SQL_CONNECTION_STRING")
    if not value:
        raise RuntimeError("SQL_CONNECTION_STRING is not set")
    return value


def storage_connection_string():
    return get_setting("STORAGE_CONNECTION_STRING")


def fault_injection_enabled():
    return get_setting("ENABLE_FAULT_INJECTION", "false").lower() == "true"
