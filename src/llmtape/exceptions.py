"""Exceptions and warnings raised by llmtape."""


class CassetteError(Exception):
    """Base class for all llmtape errors."""


class CassetteNotFoundError(CassetteError):
    """Raised when replay is required but the cassette file does not exist."""


class CassetteMismatchError(CassetteError):
    """Raised when an outgoing request does not match the recorded interaction."""


class CassetteExhaustedError(CassetteMismatchError):
    """Raised when a test makes more requests than the cassette contains."""


class CassetteExpiredWarning(UserWarning):
    """Warned when a cassette is older than the configured expiry window."""

