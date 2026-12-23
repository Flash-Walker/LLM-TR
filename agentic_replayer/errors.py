from __future__ import annotations

class ReplayError(Exception):
    """Base error with a stable, machine-readable code."""

    code = "REPLAY_ERROR"

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        if code is not None:
            self.code = code


class TraceValidationError(ReplayError):
    code = "INVALID_TRACE"


class UnsupportedActionError(TraceValidationError):
    code = "UNSUPPORTED_ACTION"


class RequestValidationError(ReplayError):
    code = "INVALID_REQUEST"


class AgentPermissionError(ReplayError):
    code = "AGENT_PERMISSION_DENIED"


class LedgerError(ReplayError):
    code = "LEDGER_ERROR"
