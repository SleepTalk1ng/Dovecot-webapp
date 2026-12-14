from dataclasses import dataclass, field
from typing import NotRequired, TypedDict


class ClientDetails(TypedDict):
    names: list[str]
    emails: list[str]


@dataclass(frozen=True)
class Project:
    code: str
    contract: str | None
    title: str
    client: str


@dataclass(frozen=True)
class Catalog:
    clients: dict[str, ClientDetails]
    projects: tuple[Project, ...]
    project_contexts: dict[str, str] = field(default_factory=dict)


class ProjectSource(TypedDict):
    account: str
    mailbox: str
    uidvalidity: int
    uid: int
    message_id: str
    received_at: int | None
    subject: str
    sender: str
    recipient: str
    sender_address: str
    references: tuple[str, ...] | list[str]
    body: str
    raw_mime: str
    cc: NotRequired[str]
    in_reply_to: NotRequired[str | None]
    attachments: NotRequired[list[str]]


@dataclass(frozen=True)
class ProjectRecord:
    project: Project
    new_client: ClientDetails | None
    source: ProjectSource


@dataclass(frozen=True)
class ProjectCatalogData:
    base: Catalog
    records: tuple[ProjectRecord, ...]
