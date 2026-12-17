from .lookup import AmbiguousMailScope, MailLookup
from .models import MatchCandidate, MatchRequest, MatchResponse, ResolvedMailSummary, TargetMail
from .service import MatchService

__all__ = [
    "AmbiguousMailScope",
    "MailLookup",
    "MatchCandidate",
    "MatchRequest",
    "MatchResponse",
    "MatchService",
    "ResolvedMailSummary",
    "TargetMail",
]
