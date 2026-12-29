"""Ask a database questions in plain English."""

from dbsay.client import DbSay
from dbsay.config import DbSayConfig, LLMConfig
from dbsay.errors import DbSayError
from dbsay.models import GlossaryTerm, TableRef, VerifiedQuery
from dbsay.observability.trace import print_trace
from dbsay.types import Answer, Clarification, Refusal, ResultWarning, SchemaAnswer, WriteProposal

__version__ = "0.1.0"

__all__ = [
    "Answer",
    "Clarification",
    "DbSay",
    "DbSayConfig",
    "DbSayError",
    "GlossaryTerm",
    "LLMConfig",
    "Refusal",
    "ResultWarning",
    "SchemaAnswer",
    "TableRef",
    "VerifiedQuery",
    "WriteProposal",
    "print_trace",
]
