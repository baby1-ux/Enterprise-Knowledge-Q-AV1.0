"""意图分类只决定检索方式，不授予权限，也不直接生成最终回答。"""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from app.services import answer_pipeline as flow, intent_bert
from app.services.llm import LLMError
from tests.conftest import create_kb, upload_markdown, SAMPLE_MARKDOWN
from tests.test_chat_api import parse_sse


def model(monkeypatch, scores, *, length=8):
    tokenizer = SimpleNamespace(encode=lambda q: SimpleNamespace(ids=[1] * length))
    session = Mock()
    session.run.return_value = [np.array([scores], dtype=np.float32)]
    cfg = {"threshold": 0.8, "temperature": 1.3, "max_length": 96}
    monkeypatch.setattr(intent_bert, "_load", lambda _: (tokenizer, session, cfg))
    return session


@pytest.mark.parametrize("label", intent_bert.LABELS)
def test_high_confidence_selects_strategy(monkeypatch, label, tmp_path):
    model(monkeypatch, [10 if key == label else 0 for key in intent_bert.LABELS])
    llm, trace = Mock(), {}
    generated = ["子问题一", "子问题二"] if label == "subqueries" else ["检索语句"]
    llm.complete.return_value = json.dumps({"route": "general", "queries": generated})
    route, searches = flow.plan("原问题", llm, "deepseek-chat", intent_dir=tmp_path, pipeline=trace)
    assert route == label and trace["classifier"] == "bert"
    if label in ("general", "direct"):
        llm.complete.assert_not_called()
        assert searches == ([] if label == "general" else ["原问题"])
    else:
        llm.complete.assert_called_once()
        assert searches == (generated if label == "subqueries" else ["原问题", "检索语句"])


@pytest.mark.parametrize("case", ["low_confidence", "too_long", "unavailable"])
def test_fallback(monkeypatch, tmp_path, case):
    if case != "unavailable":
        model(monkeypatch, [0, 1, 1, 0, 0], length=120 if case == "too_long" else 8)
    llm, trace = Mock(), {}
    llm.complete.return_value = '{"route":"step_back","queries":["上位规则"]}'
    assert flow.plan("具体情形", llm, "deepseek-chat", intent_dir=tmp_path, pipeline=trace) == (
        "step_back", ["具体情形", "上位规则"])
    assert trace["fallback"] == case and trace["classifier"] == "deepseek"
    llm.complete.assert_called_once()
    llm.complete.side_effect = LLMError("不可用")
    assert flow.plan("甲？乙？", llm, "deepseek-chat", intent_dir=tmp_path, pipeline=trace)[0] == "subqueries"
    assert trace["classifier"] == "rules"


def test_trace_survives_reload(client, auth_headers, app_env, fake_llm, monkeypatch):
    app_env.rag.intent_dir = "fixture"
    model(monkeypatch, [0, 0, 0, 0, 0])
    fake_llm.complete = Mock(return_value='{"route":"direct"}')
    kb = create_kb(client, auth_headers)["id"]
    upload_markdown(client, auth_headers, kb, SAMPLE_MARKDOWN)
    sid = client.post("/api/chat/sessions", headers=auth_headers, json={"kb_ids": [kb]}).json()["data"]["id"]
    response = client.post("/api/chat/stream", headers=auth_headers, json={
        "session_id": sid, "question": "保修期是多久？"
    })
    trace = parse_sse(response.text)[-1][1]["pipeline"]
    assert trace["confidence"] == 0.2 and trace["fallback"] == "low_confidence"
    assert trace["classifier"] == "deepseek" and trace["route"] == "direct"
    fake_llm.complete.assert_called_once()
    history = client.get(f"/api/chat/sessions/{sid}/messages", headers=auth_headers).json()["data"]
    assert history[-1]["pipeline"] == trace
