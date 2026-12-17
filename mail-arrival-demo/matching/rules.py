"""Локальные правила сопоставления входящих писем с проектами."""

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

from projects import Catalog, Project, normalize_identifier


IDENTIFIER = r"(?:PRJ-[0-9]{8}|ДГ-[0-9]{4}-[0-9]{3})"
QUOTE_SEPARATOR = re.compile(r"^[- ]*(?:original message|исходное сообщение|пересылаемое сообщение)[- :]*$", re.IGNORECASE)


@dataclass(frozen=True)
class MailForMatching:
    subject: str
    body: str
    sender: str = ""
    references: tuple[str, ...] = () # ID из References и In-Reply-To. При разборе цепочки сюда добавляются ссылки из найденных предков.
    attachments: tuple[str, ...] = ()
    history: tuple["ThreadMail", ...] = ()


@dataclass(frozen=True)
class ThreadMail:
    message_id: str
    mail: MailForMatching


class MatchSource(StrEnum):
    RULES = "rules"
    THREAD = "thread"
    LLM = "llm"
    MANUAL = "manual"


@dataclass(frozen=True)
class Match:
    rule: str
    reason: str
    project: Project | None = None
    candidates: tuple[Project, ...] = ()
    model_confidence: float | None = None

    @property
    def matched_by(self) -> MatchSource:
        if self.rule == "thread":
            return MatchSource.THREAD
        if self.rule == "gigachat" or self.rule.startswith("ai_"):
            return MatchSource.LLM
        if self.rule in {"manual", "created"}:
            return MatchSource.MANUAL
        return MatchSource.RULES

    @property
    def confidence(self) -> float | None:
        if self.project is None:
            return None
        if self.matched_by == MatchSource.LLM:
            return 0.75 if self.model_confidence is None else self.model_confidence
        return {"single_project": 0.7, "thread": 0.9, "title": 0.95, "attachment_title": 0.95}.get(self.rule, 1.0)


def normalized_words(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    return " ".join(re.findall(r"\w+", value))


def fresh_body(body: str) -> str:
    unquoted_lines = []
    for line in body.splitlines():
        stripped = line.strip()
        if QUOTE_SEPARATOR.fullmatch(stripped):
            break
        if stripped.startswith(">"):
            continue
        unquoted_lines.append(line)
    return "\n".join(unquoted_lines)


def _number_prefix(identifier: str, projects: set[Project], preselected: bool) -> str:
    if not identifier.isdecimal():
        return ""
    if not preselected:
        return r"(?:ДОГОВОР(?:А|У|ОМ|Е)?|КОНТРАКТ(?:А|У|ОМ|Е)?)\s*[№#]?\s*"

    # В CRM числовым бывает и сам project_id. Не считаем суммы и даты номерами.
    labels = []
    if any(normalize_identifier(p.code) == identifier for p in projects):
        labels.append("ПРОЕКТ")
    if any(p.contract and normalize_identifier(p.contract) == identifier for p in projects):
        labels.extend(("ДОГОВОР", "КОНТРАКТ", "СЧ[ЕЁ]Т"))
    # normalize_identifier преобразует знак № в NO.
    return rf"(?:{'|'.join(labels)})(?:А|У|ОМ|Е)?\s*(?:NO|#)?\s*"


def _identifiers_in(text: str, prefixes: dict[str, str], *, filename: bool = False) -> set[str]:
    # В имени файла дефисы и подчёркивания часто отделяют номер от названия документа.
    boundary = r"\w" if filename else r"\w-"
    normalized = normalize_identifier(text.replace("_", " ") if filename else text)
    identifiers = set(re.findall(rf"(?<![{boundary}]){IDENTIFIER}(?![{boundary}])", normalized))
    for identifier, prefix in prefixes.items():
        if re.search(rf"(?<![{boundary}]){prefix}{re.escape(identifier)}(?![{boundary}])", normalized):
            identifiers.add(identifier)
    return identifiers


def match_project(
    mail: MailForMatching, catalog: Catalog, threads: dict[str, Project], *, preselected: bool = False,
) -> Match:
    thread_projects = {reference: threads[reference] for reference in mail.references if reference in threads}
    historical_candidates: set[Project] = set()
    for parent in mail.history:
        known_project = threads.get(parent.message_id)
        if known_project is not None:
            thread_projects[parent.message_id] = known_project
            continue
        result = _match_project(parent.mail, catalog, {}, preselected=preselected)
        if result.rule == "single_project" and result.project is not None:
            historical_candidates.add(result.project)
        elif result.project is not None:
            thread_projects[parent.message_id] = result.project
        else:
            historical_candidates.update(result.candidates)

    result = _match_project(mail, catalog, thread_projects, preselected=preselected)
    if result.rule == "unknown_client" and mail.history and catalog.projects:
        candidates = tuple(project for project in catalog.projects if project in historical_candidates)
        return Match(
            "ambiguous_project", "Для выбора проекта нужно уточнить контекст цепочки.",
            candidates=candidates or catalog.projects,
        )
    return result


def _match_project(
    mail: MailForMatching, catalog: Catalog, thread_projects: dict[str, Project], *, preselected: bool,
) -> Match:
    text = f"{mail.subject}\n{fresh_body(mail.body)}"
    words = f" {normalized_words(text)} "
    sender = mail.sender.casefold().strip()
    addresses = {sender} if sender else set()
    if preselected and "@" in sender:
        addresses.add(sender.rsplit("@", 1)[1])
    matching_clients = {
        client_id for client_id, details in catalog.clients.items()
        if any(address.casefold() in addresses for address in details["emails"])
        or any(f" {normalized_words(name)} " in words for name in details["names"])
    }
    candidates = tuple(project for project in catalog.projects if project.client in matching_clients)
    if len(matching_clients) > 1:
        return Match("ambiguous_client", "Письмо указывает на нескольких клиентов.", candidates=candidates)

    projects_by_identifier: dict[str, set[Project]] = {}
    for project in catalog.projects:
        for identifier in (project.code, project.contract):
            if identifier:
                projects_by_identifier.setdefault(normalize_identifier(identifier), set()).add(project)
    prefixes = {
        identifier: _number_prefix(identifier, projects, preselected)
        for identifier, projects in projects_by_identifier.items()
    }
    text_identifiers = _identifiers_in(text, prefixes)
    attachment_identifiers = {
        identifier for filename in mail.attachments
        for identifier in _identifiers_in(filename, prefixes, filename=True)
    }
    identifiers = text_identifiers | attachment_identifiers
    unknown_identifiers = identifiers - projects_by_identifier.keys()
    if unknown_identifiers:
        return Match(
            "unknown_identifier",
            f"Номер отсутствует в справочнике: {', '.join(sorted(unknown_identifiers))}.",
            candidates=candidates,
        )

    numbered_projects = {p for identifier in identifiers for p in projects_by_identifier[identifier]}
    # CRM уже отобрала проекты. Название можно проверить даже без сведений о клиенте.
    title_pool = catalog.projects if preselected and not matching_clients else candidates
    titled_projects = {project for project in title_pool if f" {normalized_words(project.title)} " in words}
    attachment_words = tuple(f" {normalized_words(name.replace('_', ' '))} " for name in mail.attachments)
    attachment_projects = {
        project for project in catalog.projects
        if any(f" {normalized_words(project.title)} " in name for name in attachment_words)
    }
    matches = numbered_projects | set(thread_projects.values()) | titled_projects | attachment_projects
    if len(matches) > 1:
        conflicting_projects = tuple(project for project in catalog.projects if project in matches)
        return Match(
            "conflicting_projects",
            "Текст, имена вложений или цепочка указывают на разные проекты.",
            candidates=conflicting_projects,
        )

    if not matches:
        if not candidates:
            return Match("unknown_client", "По адресу, имени или компании клиент не найден в справочнике.")
        if len(candidates) == 1:
            return Match("single_project", "В справочнике у найденного клиента один проект.", project=candidates[0])
        return Match(
            "ambiguous_project",
            "У клиента несколько проектов, а в письме нет точного указания.",
            candidates=candidates,
        )

    project = next(iter(matches))
    if matching_clients and project.client not in matching_clients:
        return Match("client_conflict", "Указанный проект принадлежит другому клиенту.", candidates=candidates)
    if text_identifiers:
        return Match("identifier", "Найден точный номер проекта или договора.", project=project)
    if attachment_identifiers:
        return Match("attachment_identifier", "В имени вложения найден номер проекта или договора.", project=project)
    if titled_projects:
        reason = (
            "У клиента найден проект с указанным названием." if matching_clients else "Найдено точное название проекта."
        )
        return Match("title", reason, project=project)
    if attachment_projects:
        return Match("attachment_title", "В имени вложения найдено название проекта.", project=project)
    reference = next(iter(thread_projects))
    return Match("thread", f"Проект найден по письму {reference} в цепочке.", project=project)
