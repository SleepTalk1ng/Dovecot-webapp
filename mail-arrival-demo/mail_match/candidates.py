from dataclasses import replace

from mail_arrival import IncomingMail
from matching import Match, match_project
from projects import Catalog, ClientDetails, Project

from .models import MatchCandidate


def match_candidates(arrival: IncomingMail, candidates: list[MatchCandidate]) -> Match:
    """Строит справочник и привязки цепочки только из текущего запроса CRM."""
    clients: dict[str, ClientDetails] = {}
    projects: list[Project] = []
    threads: dict[str, Project] = {}
    mail = arrival.matching
    references = set(mail.references)
    references.update(arrival.message.references)
    if arrival.message.message_id:
        references.add(arrival.message.message_id)

    for candidate in candidates:
        name = candidate.client_name
        emails = sorted({value.casefold().removeprefix("@") for value in candidate.client_emails})
        # У одного клиента может быть несколько проектов. Отдельного client_id в CRM пока нет.
        client = f"name:{name.casefold()}" if name else f"emails:{','.join(emails)}"
        details = clients.setdefault(client, {"names": [name] if name else [], "emails": []})
        details["emails"].extend(emails)
        project = Project(candidate.project_id, candidate.contract, candidate.title, client)
        projects.append(project)
        for reference in candidate.reference_message_ids:
            if reference not in references:
                continue
            if reference in threads and threads[reference] != project:
                return Match("conflicting_projects", "Одно письмо цепочки привязано в CRM к нескольким проектам.")
            threads[reference] = project

    # Учитываем также привязку самого письма и прямые ссылки за пределами глубины поиска.
    mail = replace(mail, references=tuple(dict.fromkeys((*mail.references, *threads))))
    catalog = Catalog(clients, tuple(projects))
    result = match_project(mail, catalog, threads, preselected=True)
    if result.rule == "unknown_client":
        return Match(result.rule, "По письму не удалось однозначно определить проект.", candidates=catalog.projects)
    return result
