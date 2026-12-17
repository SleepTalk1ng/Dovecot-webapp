from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from projects import normalize_identifier


def _message_id(value: str) -> str:
    # CRM и Doveadm могут передавать идентификатор со скобками или без них.
    if value.startswith("<") and value.endswith(">"):
        value = value[1:-1]
    if not value or any(char in "<>" or char.isspace() or not char.isprintable() for char in value):
        raise ValueError("Ожидается один непустой Message-ID.")
    return f"<{value}>"


MessageId = Annotated[str, AfterValidator(_message_id)]
MailNumber = Annotated[int, Field(ge=1, lt=2**32)]
NonBlank = Annotated[str, Field(min_length=1)]


class MatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class TargetMail(MatchInput):
    user: NonBlank | None = None
    mailbox: NonBlank | None = None
    uidvalidity: MailNumber | None = None
    uid: MailNumber | None = None
    message_id: MessageId | None = None

    @field_validator("message_id", mode="before")
    @classmethod
    def webhook_empty_id(cls, value: object) -> object:
        # Вебхук передаёт пустую строку, если заголовка не было.
        return None if value == "" else value

    @model_validator(mode="after")
    def require_identifier(self) -> Self:
        if self.uid is None and self.message_id is None:
            raise ValueError("Укажите uid или message_id письма.")
        return self


class MatchCandidate(MatchInput):
    project_id: NonBlank = Field(validation_alias=AliasChoices("project_id", "code", "id"))
    title: NonBlank
    contract: NonBlank | None = None
    client_name: NonBlank | None = None
    client_emails: list[NonBlank] = Field(default_factory=list, description="Адреса или точные домены клиента.")
    reference_message_ids: list[MessageId] = Field(default_factory=list)
    context: str = ""


class MatchRequest(MatchInput):
    mail: TargetMail
    candidates: list[MatchCandidate] = Field(min_length=1)
    use_ai: bool = True

    @field_validator("candidates")
    @classmethod
    def unique_projects(cls, candidates: list[MatchCandidate]) -> list[MatchCandidate]:
        codes = {normalize_identifier(candidate.project_id) for candidate in candidates}
        if len(codes) != len(candidates):
            raise ValueError("Каждый project_id должен встречаться только один раз.")
        return candidates


class ResolvedMailSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user: str
    mailbox: str
    uidvalidity: int
    uid: int
    message_id: str
    subject: str
    sender: str
    recipient: str
    received_at: datetime | None


class MatchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    matched: bool
    project_id: str | None
    confidence: float = Field(ge=0, le=1)
    method: Literal["rule", "ai", "none"]
    rule: str
    reason: str
    mail: ResolvedMailSummary
