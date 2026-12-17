"""llmtape — offline record/replay cassettes for LLM API calls."""

from llmtape.cassette import CASSETTE_VERSION, Cassette, Interaction, RequestData, ResponseData
from llmtape.exceptions import (
    CassetteError,
    CassetteExhaustedError,
    CassetteExpiredWarning,
    CassetteMismatchError,
    CassetteNotFoundError,
)
from llmtape.matcher import Matcher
from llmtape.scrubber import REDACTED, Scrubber
from llmtape.session import Mode, Tape, use
from llmtape.transport import AsyncTapeTransport, TapeTransport

__version__ = "0.1.0"

__all__ = [
    "CASSETTE_VERSION",
    "REDACTED",
    "AsyncTapeTransport",
    "Cassette",
    "CassetteError",
    "CassetteExhaustedError",
    "CassetteExpiredWarning",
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
    "use",
]
