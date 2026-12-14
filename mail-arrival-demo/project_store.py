"""Чтение базового справочника и работа с проектами демо."""

import json
import os
import tempfile
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

from projects import Catalog, Project, ProjectCatalogData, ProjectRecord


def load_catalog_file(path: Path) -> Catalog:
    data = json.loads(path.read_text(encoding="utf-8"))
    contexts = data.get("project_contexts", {})
    if not isinstance(contexts, dict) or any(not isinstance(value, str) for value in contexts.values()):
        raise ValueError("Контексты проектов должны быть строками, заданными по коду проекта.")
    return Catalog(
        clients=data["clients"], projects=tuple(Project(**row) for row in data["projects"]),
        project_contexts=contexts,
    )


class SessionProjectRepository:
    def __init__(self, catalog_path: Path) -> None:
        self._catalog_path = catalog_path
        self._records: tuple[ProjectRecord, ...] = ()
        self._write_lock = Lock()

    def read(self) -> ProjectCatalogData:
        return ProjectCatalogData(load_catalog_file(self._catalog_path), self._records)

    def append(
        self, prepare: Callable[[ProjectCatalogData], tuple[ProjectRecord, Catalog]],
    ) -> tuple[ProjectRecord, Catalog]:
        with self._write_lock:
            record, catalog = prepare(self.read())
            self._records = (*self._records, record)
        return record, catalog


class JsonProjectRepository:
    def __init__(self, catalog_path: Path, state_path: Path) -> None:
        self._catalog_path = catalog_path
        self._state_path = state_path
        self._write_lock = Lock()

    def read(self) -> ProjectCatalogData:
        return self._read_data(self._read_records())

    def append(
        self, prepare: Callable[[ProjectCatalogData], tuple[ProjectRecord, Catalog]],
    ) -> tuple[ProjectRecord, Catalog]:
        with self._write_lock:
            records = self._read_records()
            record, catalog = prepare(self._read_data(records))
            records.append({
                "project": asdict(record.project), "new_client": record.new_client,
                "created_at": datetime.now(timezone.utc).isoformat(), "source": record.source,
            })
            self._save(records)
        return record, catalog

    def _read_records(self) -> list[dict[str, Any]]:
        try:
            records = json.loads(self._state_path.read_text(encoding="utf-8"))["records"]
        except FileNotFoundError:
            return []
        if not isinstance(records, list):
            raise ValueError("В локальном файле ожидается список созданных проектов.")
        return records

    def _read_data(self, records: list[dict[str, Any]]) -> ProjectCatalogData:
        base = load_catalog_file(self._catalog_path)
        created = tuple(
            ProjectRecord(Project(**record["project"]), record["new_client"], record["source"])
            for record in records
        )
        return ProjectCatalogData(base, created)

    def _save(self, records: list[dict[str, Any]]) -> None:
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self._state_path.parent,
                prefix=".created-projects-", suffix=".tmp", delete=False,
            ) as output:
                temporary_path = Path(output.name)
                json.dump({"records": records}, output, ensure_ascii=False, indent=2)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            temporary_path.replace(self._state_path)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
