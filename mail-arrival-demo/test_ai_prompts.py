import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import settings
from ai_matcher import GigaChatMatcher
from ai_prompts import PROMPT_V1, PROMPT_V2, PROMPT_V3
from matching import MailForMatching
from projects import Project


VERSION = "GIGACHAT_PROMPT_VERSION"


@pytest.mark.parametrize(("version", "dotenv", "expected"), [
    (None, {}, PROMPT_V1),
    ("", {}, PROMPT_V1),
    ("v1", {}, PROMPT_V1),
    (None, {VERSION: "v2"}, PROMPT_V2),
    (" V3 ", {VERSION: "v2"}, PROMPT_V3),
])
def test_matcher_selects_system_prompt_once_at_startup(monkeypatch, version, dotenv, expected):
    monkeypatch.setattr(settings, "FILE_ENVIRONMENT", dotenv)
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test-only")
    if version is None:
        monkeypatch.delenv(VERSION, raising=False)
    else:
        monkeypatch.setenv(VERSION, version)
    matcher = GigaChatMatcher.from_environment()
    assert matcher is not None
    monkeypatch.setenv(VERSION, "changed-after-startup")

    project = Project("C-42", None, "Склад", "client")
    body = "На рампе не открываются ворота."
    answer = json.dumps({
        "selected_number": 1, "confidence": 0.85,
        "reason": "Указана рампа склада.", "evidence": "На рампе не открываются ворота",
    })
    matcher.client = AsyncMock()
    message = SimpleNamespace(content=answer)
    matcher.client.achat.return_value = SimpleNamespace(choices=[SimpleNamespace(message=message)])
    result = asyncio.run(matcher.resolve(MailForMatching("Ремонт", body), None, (project,), {"C-42": "Рампа"}))
    assert result.project == project and result.confidence == 0.85
    payload = matcher.client.achat.await_args.args[0]
    system, user = payload["messages"]
    assert system == {"role": "system", "content": expected}
    assert "selected_number" in expected and "project_code" not in expected
    assert project.code not in user["content"]
    assert user["role"] == "user" and json.loads(user["content"])["Текущее письмо"]["body"] == body
    assert (payload["temperature"], payload["max_tokens"]) == (0.1, 250)


def test_invalid_version_only_matters_when_ai_is_enabled(monkeypatch):
    monkeypatch.setenv(VERSION, "v4")
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "")
    assert GigaChatMatcher.from_environment() is None
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "test-only")
    with pytest.raises(ValueError, match=VERSION):
        GigaChatMatcher.from_environment()


def test_v3_adds_examples_of_matches_and_abstentions_to_v2():
    assert PROMPT_V2 != PROMPT_V1 and PROMPT_V3.startswith(PROMPT_V2)
    examples = PROMPT_V3[len(PROMPT_V2):].split("\nВход ")[1:]
    assert len(examples) == 4
    for example, expected in zip(examples, (1, 2, None, None), strict=True):
        source, answer = example.split("\nОтвет\n")
        data = json.loads(source)
        item = json.loads(answer.splitlines()[0])
        assert set(item) == {"selected_number", "reason", "evidence", "confidence"}
        assert item["selected_number"] == expected and item["reason"]
        if item["selected_number"] is None:
            assert item["confidence"] is None and item["evidence"] is None
        else:
            assert 0 < len(item["evidence"]) <= 240 and item["confidence"] in (0.70, 0.85, 0.95)
            messages = [data["Текущее письмо"], *data.get("Контекст предыдущей переписки по цепочке", [])]
            assert any(item["evidence"] in msg["body"] for msg in messages)
