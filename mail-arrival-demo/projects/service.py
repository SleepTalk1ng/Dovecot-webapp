from collections.abc import Callable
from functools import partial
from typing import Protocol
from uuid import uuid4

from .identifiers import normalize_identifier
from .models import Catalog, ClientDetails, Project, ProjectCatalogData, ProjectRecord, ProjectSource


class ProjectInputError(Exception):
    pass


class ProjectRepository(Protocol):
    def read(self) -> ProjectCatalogData: ...

    def append(
        self, prepare: Callable[[ProjectCatalogData], tuple[ProjectRecord, Catalog]],
    ) -> tuple[ProjectRecord, Catalog]:
        """Готовит проект по актуальным данным и добавляет его до снятия блокировки записи."""
        ...


class ProjectService:
    def __init__(self, repository: ProjectRepository) -> None:
        self._repository = repository

    def catalog(self) -> Catalog:
        data = self._repository.read()
        return _merge_catalog(data.base, data.records)

    def load_for_account(self, account: str) -> tuple[Catalog, dict[str, str]]:
        catalog, threads = self.load_for_board()
        return catalog, {mid: code for (user, mid), code in threads.items() if user == account}

    def load_for_board(self) -> tuple[Catalog, dict[tuple[str, str], str]]:
        data = self._repository.read()
        catalog = _merge_catalog(data.base, data.records)
        threads = {
            (record.source["account"], record.source["message_id"]): record.project.code
            for record in data.records
            if record.source["message_id"]
        }
        return catalog, threads

    def list_projects(self) -> list[Project]:
        return list(self.catalog().projects)

    def list_clients(self) -> list[dict[str, str]]:
        options = [
            {"id": key, "name": next(iter(details["names"]), key)}
            for key, details in self.catalog().clients.items()
        ]
        return sorted(options, key=lambda client: client["name"].casefold())

    def create(
        self, *, title: str, contract: str, client_id: str | None, client_name: str, source: ProjectSource,
    ) -> tuple[Project, Catalog]:
        title, contract = title.strip(), contract.strip()
        if not title:
            raise ProjectInputError("Название проекта обязательно.")

        record, catalog = self._repository.append(partial(
            _prepare_project, title=title, contract=contract, client_id=client_id,
            client_name=client_name, source=source,
        ))
        return record.project, catalog


def _prepare_project(
    data: ProjectCatalogData, *, title: str, contract: str, client_id: str | None,
    client_name: str, source: ProjectSource,
) -> tuple[ProjectRecord, Catalog]:
    catalog = _merge_catalog(data.base, data.records)
    source_key = _source_key(source)
    if any(_source_key(record.source) == source_key for record in data.records):
        raise ProjectInputError("Из этого письма уже создан проект.")

    identifiers = set(_project_identifiers(catalog.projects))
    contract_id = normalize_identifier(contract)
    if contract_id in identifiers:
        raise ProjectInputError("Этот номер договора уже есть в справочнике.")

    new_client: ClientDetails | None = None
    if client_id is None:
        name = client_name.strip()
        if not name:
            raise ProjectInputError("Необходимо указать имя нового клиента или название компании.")
        client_id = uuid4().hex
        sender = source["sender_address"].strip()
        new_client = {"names": [name], "emails": [sender] if sender else []}
    elif client_id not in catalog.clients:
        raise ProjectInputError("Выбранный клиент отсутствует в справочнике.")

    code = next(
        code for number in range(1, 10**8)
        if (code := f"PRJ-{number:08d}") not in identifiers and code != contract_id
    )
    project = Project(code=code, contract=contract or None, title=title, client=client_id)
    record = ProjectRecord(project, new_client, source)
    return record, _merge_catalog(data.base, (*data.records, record))


def _source_key(source: ProjectSource) -> tuple[str, str, int, int]:
    return source["account"], source["mailbox"], source["uidvalidity"], source["uid"]


def _project_identifiers(projects: tuple[Project, ...]) -> list[str]:
    return [
        normalize_identifier(value)
        for project in projects for value in (project.code, project.contract) if value
    ]


def _merge_catalog(base: Catalog, records: tuple[ProjectRecord, ...]) -> Catalog:
    clients = dict(base.clients)
    for record in records:
        if record.new_client is not None:
            clients[record.project.client] = record.new_client

    projects = (*base.projects, *(record.project for record in records))
    identifiers = _project_identifiers(projects)
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("В справочнике повторяются номера проектов или договоров.")
    if any(project.client not in clients for project in projects):
        raise ValueError("Справочник содержит проект без клиента.")
    return Catalog(clients, projects, base.project_contexts)
