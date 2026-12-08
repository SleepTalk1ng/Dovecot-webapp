"""Локальные правила сопоставления входящих писем с проектами."""

import re
import unicodedata
from dataclasses import dataclass

from projects import Catalog, Project, normalize_identifier


IDENTIFIER = re.compile(r"(?<![\w-])(?:PRJ-[0-9]{8}|ДГ-[0-9]{4}-[0-9]{3})(?![\w-])")
QUOTE_SEPARATOR = re.compile(r"^[- ]*(?:original message|исходное сообщение|пересылаемое сообщение)[- :]*$", re.IGNORECASE)


@dataclass(frozen=True)
class MailForMatching:
    subject: str
    body: str
    sender: str = ""
    references: tuple[str, ...] = ()


@dataclass(frozen=True)
class Match:
    rule: str
    reason: str
    project: Project | None = None
    candidates: tuple[Project, ...] = ()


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


def match_project(mail: MailForMatching, catalog: Catalog, threads: dict[str, Project]) -> Match:
    text = f"{mail.subject}\n{fresh_body(mail.body)}"
    words = f" {normalized_words(text)} "
    sender = mail.sender.casefold().strip()
    matching_clients = {
        client_id for client_id, details in catalog.clients.items()
        if sender in {address.casefold() for address in details["emails"]}
        or any(f" {normalized_words(name)} " in words for name in details["names"])
    }
    candidates = tuple(project for project in catalog.projects if project.client in matching_clients)
    if len(matching_clients) > 1:
        return Match("ambiguous_client", "Письмо указывает на нескольких клиентов.", candidates=candidates)

    identifier_text = normalize_identifier(text)
    identifiers = set(IDENTIFIER.findall(identifier_text))
    projects_by_identifier = {
        normalize_identifier(identifier): project
        for project in catalog.projects
        for identifier in (project.code, project.contract)
        if identifier
    }
    for identifier in projects_by_identifier:
        prefix = r"(?:ДОГОВОР(?:А|У|ОМ|Е)?|КОНТРАКТ(?:А|У|ОМ|Е)?)\s*[№#]?\s*" if identifier.isdecimal() else ""
        if re.search(rf"(?<![\w-]){prefix}{re.escape(identifier)}(?![\w-])", identifier_text):
            identifiers.add(identifier)
    unknown_identifiers = identifiers - projects_by_identifier.keys()
    if unknown_identifiers:
        return Match(
            "unknown_identifier",
            f"Номер отсутствует в справочнике: {', '.join(sorted(unknown_identifiers))}.",
            candidates=candidates,
        )

    numbered_projects = {projects_by_identifier[identifier] for identifier in identifiers}
    thread_projects = {threads[reference] for reference in mail.references if reference in threads}
    titled_projects = {project for project in candidates if f" {normalized_words(project.title)} " in words}
    matches = numbered_projects | thread_projects | titled_projects
    if len(matches) > 1:
        conflicting_projects = tuple(project for project in catalog.projects if project in matches)
        return Match(
            "conflicting_projects",
            "Номера, названия или цепочка указывают на разные проекты.",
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
    if numbered_projects:
        return Match("identifier", "Найден точный номер проекта или договора.", project=project)
    if thread_projects:
        return Match("thread", "Проект найден по ранее разобранному письму в цепочке.", project=project)
    return Match("title", "У клиента найден проект с указанным названием.", project=project)
