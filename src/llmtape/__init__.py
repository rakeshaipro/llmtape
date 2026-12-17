"""llmtape — offline record/replay cassettes for LLM API calls."""

from llmtape.cassette import CASSETTE_VERSION, Cassette, Interaction, RequestData, ResponseData
from llmtape.exceptions import (
    CassetteError,
    CassetteExhaustedError,
    CassetteMismatchError,
    CassetteNotFoundError,
)
from llmtape.matcher import DEFAULT_IGNORED_BODY_FIELDS, Matcher, body_fingerprint
from llmtape.scrubber import REDACTED, Scrubber
from llmtape.session import Mode, Tape, use
from llmtape.transport import AsyncTapeTransport, TapeTransport

__version__ = "0.1.0"

__all__ = [
    "CASSETTE_VERSION",
    "DEFAULT_IGNORED_BODY_FIELDS",
    "REDACTED",
    "AsyncTapeTransport",
    "Cassette",
    "CassetteError",
    "CassetteExhaustedError",
    "CassetteMismatchError",
    "CassetteNotFoundError",
    "Interaction",
    "Matcher",
    "Mode",
    "RequestData",
    "ResponseData",
    "Scrubber",
    "Tape",
    "TapeTransport",
    "__version__",
    "body_fingerprint",
    "use",
]
