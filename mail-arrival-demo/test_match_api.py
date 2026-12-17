import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from ai_matcher import GigaChatMatcher
from app import app
from doveadm import Doveadm, DoveadmError
from matching import MailForMatching, match_project
from projects import Catalog, Project
from settings import SEARCH_TIMEZONE


URL = "/api/v1/match"
ROOT = Path(__file__).resolve().parent
USER = "demo@example.test"
MID = "<mail@client.test>"
PROJECT = {"project_id": "1024", "title": "Личный кабинет"}
SECOND = {"project_id": "1025", "title": "Мобильное приложение"}


def row(body="Согласовано.", *, subject="Приёмка", extra_headers="", uid=6, message_id=MID):
    return {
        "uid": str(uid),
        "date.received.unixtime": "1768467960",
        "text": (
            f"From: sales@client.test\nTo: {USER}\nSubject: {subject}\n"
            f"Message-ID: {message_id}\n{extra_headers}\n{body}"
        ),
    }


def fixture_row(uid, filename):
    path = ROOT.parent / "messages" / "mime" / filename
    return {"uid": str(uid), "text": path.read_bytes().decode("ascii")}


@pytest.fixture
def api(request):
    resolver = GigaChatMatcher("test-only")
    resolver.client = AsyncMock()
    configured = getattr(request, "param", True)
    with (
        patch.dict("os.environ", {
            "MAIL_DISCOVERY_MODE": "userdb", "MAIL_USERS": "*", "MAIL_EXCLUDED_USERS": "private@example.test",
            "MAILBOXES": "*", "MAIL_EXCLUDED_MAILBOXES": "Trash", "CRM_WEBHOOK_URL": "",
        }),
        patch("app.watch_inbox"),
        patch("app.GigaChatMatcher.from_environment", return_value=resolver if configured else None),
        patch.object(Doveadm, "list_users", return_value=[USER, "private@example.test"]) as users,
        patch.object(Doveadm, "mailbox_statuses", return_value={"INBOX": (7, 10), "Trash": (6, 3)}) as folders,
        patch.object(Doveadm, "status", return_value=(7, 10)) as status,
        patch.object(Doveadm, "command", return_value=[row()]) as command,
        TestClient(app, base_url="http://localhost") as client,
    ):
        yield SimpleNamespace(
            client=client, users=users, folders=folders, status=status, command=command, ai=resolver.client.achat,
        )


def post(api, *, mail=None, candidates=None, **kwargs):
    return api.client.post(URL, json={
        "mail": {"uid": 6} if mail is None else mail,
        "candidates": [PROJECT] if candidates is None else candidates,
        **kwargs,
    })


def example(name):
    return json.loads((ROOT / "examples" / f"match-by-{name}.json").read_text(encoding="utf-8"))


def test_uid_example_returns_webhook_identity_and_does_not_change_board(api):
    request = example("uid")
    api.command.return_value = [{
        **fixture_row(6, "06-mobile-1.eml"), "date.received.unixtime": "1768467960",
    }]
    response = api.client.post(URL, json=request)
    assert response.status_code == 200
    result = response.json()
    assert result["matched"] and result["project_id"] == "1025"
    assert (result["method"], result["rule"], result["confidence"]) == ("rule", "identifier", 1.0)
    assert result["reason"]
    assert result["mail"] == {
        **request["mail"], "subject": "Стенд для приёмки", "sender": "Отдел поставок <dispatch@example.test>",
        "recipient": "Демо ящик <demo@example.test>",
        "received_at": datetime.fromtimestamp(1768467960, SEARCH_TIMEZONE).isoformat().replace("+00:00", "Z"),
    }
    assert api.command.call_args.kwargs["query"] == ["mailbox", "INBOX", "uid", "6:6"]
    _, snapshot = api.client.portal.call(app.state.inbox.wait_for_snapshot, -1, 1)
    assert not snapshot.messages
    api.ai.assert_not_awaited()


def test_message_id_example_ignores_partial_match_and_uses_crm_thread(api):
    request = example("message-id")
    message_id = request["mail"]["message_id"]
    api.command.side_effect = [
        [
            {"mailbox": "INBOX", "uid": "3", "hdr.message-id": message_id.strip("<>")},
            {"mailbox": "INBOX", "uid": "4", "hdr.message-id": "<other-cabinet-3@fixtures.example.test>"},
        ],
        [fixture_row(3, "03-cabinet-3.eml")],
        [],
    ]
    result = api.client.post(URL, json=request).json()
    assert (result["project_id"], result["confidence"], result["rule"]) == ("1024", 0.9, "thread")
    assert result["mail"]["uid"] == 3 and result["mail"]["message_id"] == message_id
    assert result["mail"]["received_at"] is None
    assert api.command.call_args_list[0].kwargs["query"] == [
        "mailbox", "INBOX", "HEADER", "Message-ID", message_id.strip("<>"),
    ]


@pytest.mark.parametrize("overrides", [
    {"mail": {}}, {"mail": {"uid": True}}, {"mail": {"uid": 2**32}}, {"mail": {"uid": 0}},
    {"mail": {"uid": 6, "uidvalidity": 0}}, {"mail": {"message_id": "<>"}},
    {"mail": {"message_id": " "}}, {"mail": {"uid": 6, "user": " "}}, {"mail": {"uid": 6, "extra": 1}},
    {"candidates": []}, {"candidates": [PROJECT, PROJECT]}, {"candidates": [{**PROJECT, "title": "  "}]},
    {"candidates": [{**PROJECT, "extra": 1}]}, {"use_ai": "false"}, {"extra": True},
])
def test_invalid_requests_are_rejected_before_mail_access(api, overrides):
    assert post(api, **overrides).status_code == 422
    api.users.assert_not_called()
    api.ai.assert_not_awaited()


def test_scope_filters_and_uid_ambiguity(api):
    api.users.return_value = [USER, "sales@example.test", "private@example.test"]
    api.folders.return_value = {"INBOX": (7, 10), "Sent": (7, 8), "Trash": (7, 2)}
    for mail, expected in [
        ({"uid": 6}, 400), ({"uid": 6, "user": USER}, 400),
        ({"uid": 6, "user": "private@example.test"}, 404),
        ({"uid": 6, "user": USER, "mailbox": "Trash"}, 404),
        ({"message_id": MID, "mailbox": "Trash"}, 404),
        ({"message_id": MID, "user": "private@example.test"}, 404),
    ]:
        assert post(api, mail=mail).status_code == expected
    api.command.assert_not_called()
    result = post(api, mail={"uid": 6, "user": "sales@example.test", "mailbox": "Sent"}).json()
    assert result["mail"]["user"] == "sales@example.test"
    assert result["mail"]["mailbox"] == "Sent"
    assert api.command.call_args.kwargs["query"] == ["mailbox", "Sent", "uid", "6:6"]


def test_stale_generation_changed_folder_and_wrong_message_id(api):
    assert post(api, mail={"uid": 6, "uidvalidity": 8, "message_id": MID}).status_code == 409
    api.command.assert_not_called()
    assert post(api, mail={"uid": 6, "message_id": "other@example.test"}).status_code == 409
    api.status.return_value = (8, 11)
    assert post(api).status_code == 409
    api.ai.assert_not_awaited()


def test_duplicate_message_id_requires_specific_folder(api):
    api.folders.return_value = {"INBOX": (7, 10), "Archive": (7, 9)}
    hits = [{"mailbox": folder, "uid": "6", "hdr.message-id": MID} for folder in ("INBOX", "Archive")]
    api.command.side_effect = [hits, hits[1:], [row()]]
    assert post(api, mail={"message_id": MID}).status_code == 409
    result = post(api, mail={"user": USER, "mailbox": "Archive", "message_id": MID.strip("<>")}, use_ai=False)
    assert result.json()["mail"]["mailbox"] == "Archive"
    assert api.command.call_count == 3


@pytest.mark.parametrize("mail", [{"uid": 6}, {"message_id": MID}])
def test_not_found_and_upstream_failure_are_distinct(api, mail):
    api.command.return_value = []
    assert post(api, mail=mail).status_code == 404
    api.command.side_effect = DoveadmError("private upstream error")
    response = post(api, mail=mail)
    assert response.status_code == 502 and "private" not in response.text
    api.ai.assert_not_awaited()


@pytest.mark.parametrize(("candidate", "body", "rule"), [
    ({"id": "1024", "title": PROJECT["title"]}, "Готов личный кабинет.", "title"),
    ({"code": "1024", "title": PROJECT["title"]}, "Согласован проект №1024.", "identifier"),
    ({**PROJECT, "contract": "8675"}, "Подготовьте счёт №8675", "identifier"),
    ({**PROJECT, "reference_message_ids": ["mail@client.test"]}, "Спасибо!", "thread"),
    ({**PROJECT, "client_emails": ["CLIENT.TEST"]}, "Спасибо!", "single_project"),
    ({**PROJECT, "client_emails": ["sales@client.test"]}, "Спасибо!", "single_project"),
    ({**PROJECT, "client_name": "Северный ветер"}, "Заказчик Северный Ветер", "single_project"),
])
def test_strong_signal_skips_ai(api, candidate, body, rule):
    api.command.return_value = [row(body)]
    result = post(api, candidates=[candidate, SECOND]).json()
    assert result["project_id"] == "1024" and result["rule"] == rule and result["method"] == "rule"
    api.ai.assert_not_awaited()


def test_thread_does_not_persist_between_requests(api):
    reply = row(extra_headers="In-Reply-To: <original@client.test>\n")
    api.command.side_effect = [[reply], [], [reply], []]
    for project in (PROJECT, SECOND):
        candidate = {**project, "reference_message_ids": ["original@client.test"]}
        result = post(api, candidates=[candidate]).json()
        assert result["project_id"] == project["project_id"] and result["rule"] == "thread"
    api.ai.assert_not_awaited()


@pytest.mark.parametrize(("subject", "sender"), [
    ("Выставлен счёт №8675", ""), ("Личный кабинет", ""), ("Приёмка", "sales@client.test"),
])
def test_crm_extensions_are_not_used_by_the_board(subject, sender):
    catalog = Catalog(
        {"client": {"names": [], "emails": ["client.test"]}},
        (Project("PRJ-00000001", "8675", "Личный кабинет", "client"),),
    )
    mail = MailForMatching(subject, "", sender)
    assert match_project(mail, catalog, {}).project is None
    assert match_project(mail, catalog, {}, preselected=True).project == catalog.projects[0]


def test_mime_attachment_uses_crm_project_instead_of_board_catalog(api):
    api.command.return_value = [row(
        extra_headers='Content-Disposition: attachment; filename="spec_PRJ-00000001.pdf"\n',
    )]
    candidate = {**SECOND, "contract": "PRJ-00000001"}
    result = post(api, candidates=[PROJECT, candidate]).json()
    assert result["project_id"] == "1025" and result["rule"] == "attachment_identifier"
    api.ai.assert_not_awaited()


@pytest.mark.parametrize(("first", "second", "body"), [
    ({"reference_message_ids": [MID]}, {"reference_message_ids": [MID]}, "Спасибо"),
    ({"contract": "ДГ-2026-001"}, {"contract": "ДГ-2026-001"}, "Договор ДГ-2026-001"),
    ({"reference_message_ids": [MID]}, {"contract": "ДГ-2026-002"}, "Договор ДГ-2026-002"),
])
def test_conflicting_evidence_never_goes_to_ai(api, first, second, body):
    api.command.return_value = [row(body)]
    result = post(api, candidates=[{**PROJECT, **first}, {**SECOND, **second}]).json()
    assert not result["matched"] and result["rule"] == "conflicting_projects"
    assert result["method"] == "none" and result["confidence"] == 0 and result["project_id"] is None
    api.ai.assert_not_awaited()


@pytest.mark.parametrize(("api", "use_ai"), [(False, True), (True, False)], indirect=["api"])
def test_rules_only_do_not_select_a_project_by_number_of_items_or_partial_domain(api, use_ai):
    api.command.return_value = [row("Получили 1024 шт.", message_id="")]
    result = post(
        api, mail={"uid": 6, "message_id": ""}, candidates=[{**PROJECT, "client_emails": ["test"]}], use_ai=use_ai,
    ).json()
    assert result["mail"]["message_id"] == ""
    assert not result["matched"] and result["method"] == "none"
    api.ai.assert_not_awaited()


def chat_response(number, quote):
    answer = json.dumps({
        "selected_number": number, "confidence": 0.82 if number is not None else None,
        "reason": "Есть подтверждение." if number is not None else "Нет данных.", "evidence": quote,
    })
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=answer))])


def test_gigachat_receives_crm_context_and_parent_and_requires_a_real_quote(api):
    parent_id = "<parent@client.test>"
    api.command.side_effect = [
        [row(extra_headers=f"References: {parent_id}\n")],
        [{"uid": "1", "hdr.message-id": parent_id}],
        [row("Ждём выгрузку актов.", uid=1, message_id=parent_id)],
    ]
    common = {"client_name": "Бета", "client_emails": ["client.test"]}
    candidates = [
        {**PROJECT, **common, "contract": "ДГ-2026-001", "context": "Выгрузка актов"},
        {**SECOND, **common, "context": "Вход по SMS"},
    ]
    api.ai.return_value = chat_response(1, "выгрузку актов")
    result = post(api, candidates=candidates).json()
    assert result["matched"] and result["project_id"] == "1024"
    assert (result["method"], result["confidence"], result["rule"]) == ("ai", 0.82, "gigachat")
    assert parent_id in result["reason"]
    prompt = json.loads(api.ai.await_args.args[0]["messages"][1]["content"])
    assert prompt["projects"][0] == {
        "number": 1, "title": PROJECT["title"], "contract": "ДГ-2026-001",
        "context": "Выгрузка актов", "client_name": "Бета",
    }
    assert prompt["Контекст предыдущей переписки по цепочке"][0]["message_id"] == parent_id


@pytest.mark.parametrize("count", [2, 5, 10])
def test_selection_uses_the_order_after_filtering_and_keeps_the_crm_id(api, count):
    selected_id = "4d99c514-29c0-48b8-9f93-63738771af85"
    selected = {"project_id": selected_id, "title": "Цех упаковки", "client_emails": ["client.test"]}
    others = [
        {"project_id": f"crm-{i}", "title": f"Склад {i}", "client_emails": ["client.test"]}
        for i in range(1, count)
    ]
    excluded = {**PROJECT, "client_emails": ["other.test"]}
    api.command.return_value = [row("Остановился конвейер.")]
    for number, visible in [(count, [*others, selected]), (1, [selected, *others])]:
        api.ai.return_value = chat_response(number, "Остановился конвейер")
        result = post(api, candidates=[excluded, *visible]).json()
        assert result["method"] == "ai" and result["project_id"] == selected_id
        assert "number" not in result and "selected_number" not in result
        content = api.ai.await_args.args[0]["messages"][1]["content"]
        projects = json.loads(content)["projects"]
        assert [p["number"] for p in projects] == list(range(1, count + 1))
        assert [p["title"] for p in projects] == [c["title"] for c in visible]
        assert all("code" not in p and "project_id" not in p for p in projects)
        assert all(c["project_id"] not in content for c in visible)


@pytest.mark.parametrize("number", [0, -1, 3, 1.0, 1.5, True, False, "1", "Mobilnoe_prilozhenie"])
def test_invalid_ai_number_cannot_select_a_project(api, number):
    api.ai.return_value = chat_response(number, "Согласовано")
    result = post(api, candidates=[PROJECT, SECOND]).json()
    assert result["rule"] == "ai_invalid_response" and result["project_id"] is None


@pytest.mark.parametrize(("answer", "rule"), [
    (TimeoutError("private SDK error"), "ai_api_error"),
    (chat_response(None, None), "ai_no_match"),
    (chat_response(1, "вымышленная цитата"), "ai_no_match"),
])
def test_bad_ai_result_returns_no_match(api, answer, rule):
    api.ai.side_effect = [answer]
    response = post(api, candidates=[PROJECT, SECOND])
    assert response.status_code == 200
    result = response.json()
    assert not result["matched"] and result["project_id"] is None
    assert (result["method"], result["confidence"], result["rule"]) == ("none", 0, rule)
    assert result["reason"] and "private" not in result["reason"]


def test_openapi_and_candidate_limit(api):
    schema = api.client.get("/openapi.json").json()["paths"][URL]["post"]
    assert schema["tags"] == ["Matching"]
    assert {"200", "400", "404", "409", "422", "502"} <= schema["responses"].keys()
    many = [{**PROJECT, "project_id": str(num)} for num in range(11)]
    result = post(api, candidates=many).json()
    assert not result["matched"] and result["rule"] == "ai_too_many_candidates"
    api.ai.assert_not_awaited()
