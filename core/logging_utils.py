import json
import logging

_logger = logging.getLogger("coursereg")
_logger.setLevel(logging.INFO)


def log_event(event, **fields):
    """One JSON line per event so the entries can be queried in Log Analytics."""
    _logger.info(json.dumps({"event": event, **fields}, default=str))
