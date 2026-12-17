"""Errors the application raises on purpose.

Each error that a finance user could cause carries the reason code from the
result schema it corresponds to, so later layers never have to guess one.
Technical faults carry no reason code: the schema does not define one.
"""
from __future__ import annotations


class AppError(Exception):
    """Base class for expected errors."""

    reason_code: str | None = None


class ConfigError(AppError):
    """The environment or DATA_DIR is not usable."""


class UnsafePathError(AppError):
    """A path or identifier would escape its allowed folder."""


class QueryError(AppError):
    """A query failed, timed out or returned too many rows."""


class QueryNotAllowedError(QueryError):
    """A statement tried to do something other than read the approved tables."""


class ModelError(AppError):
    """The model service did not give a usable reply."""


class ModelUnavailableError(ModelError):
    """The service refused, timed out or stayed over its rate limit."""


class ModelOutputError(ModelError):
    """The model's replies broke their contract."""


class ModelBudgetError(ModelError):
    """The run used all the model calls it is allowed."""


class UnverifiedAnswerError(AppError):
    """No answer passed the checks within the allowed attempts."""


class ToolPermissionError(AppError):
    """An agent asked for a tool or record outside its permissions."""


class GroundingError(AppError):
    """An agent's request does not match the question. The agent may correct it."""


class DataIntegrityError(AppError):
    """The source data breaks an assumption the calculations depend on."""


class AmbiguousQuestionError(AppError):
    """More than one valid reading exists, and the request does not choose."""

    reason_code = "AMBIGUOUS_QUESTION"


class DataNotAvailableError(AppError):
    """The request needs data that is not held."""

    reason_code = "DATA_NOT_AVAILABLE"


class UnsupportedRequestError(DataNotAvailableError):
    """The approved definitions or the stored fields cannot support the request."""
