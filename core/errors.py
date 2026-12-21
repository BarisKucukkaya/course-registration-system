"""Technical error types.

Business rejections are not exceptions; they are returned as results with a
rejection code. Only technical failures raise.
"""

TRANSIENT_STATUS = 503
PERMANENT_STATUS = 424


class ServiceError(Exception):
    http_status = 500
    error_type = "ERROR"

    def __init__(self, message, step=None):
        super().__init__(message)
        self.message = message
        self.step = step


class TransientError(ServiceError):
    """Temporary failure. The workflow retries the call."""

    http_status = TRANSIENT_STATUS
    error_type = "TRANSIENT"


class PermanentError(ServiceError):
    """Failure that retrying will not fix. The workflow goes to its failure handler."""

    http_status = PERMANENT_STATUS
    error_type = "PERMANENT"
