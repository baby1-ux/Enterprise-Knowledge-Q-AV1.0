"""普通问答链路。使用独立数据库，模拟模型和缓存，不产生 API 费用。"""

import json
from types import SimpleNamespace

import pytest
from redis.exceptions import ConnectionError
from sqlalchemy import select

from app.db.models import Chunk, Document
from app.services import answer_pipeline as flow, faq
from app.services.llm import LLMError
from app.services.reranker import RerankError
from app.services.retriever import RetrievedChunk, RetrievalError
from app.services.parsing.base import ParsedBlock
from app.services.splitter import TextSplitter
from tests.conftest import SAMPLE_MARKDOWN, create_kb, upload_markdown
from tests.test_chat_api import parse_sse


def ask(client, headers, kb, question, session=None):
    if not session:
        session = client.post("/api/chat/sessions", headers=headers, json={
            "kb_ids": [kb], "retrieval_mode": "hybrid"
        }).json()["data"]["id"]
    response = client.post("/api/chat/stream", headers=headers, json={
        "session_id": session, "question": question
    })
    events = parse_sse(response.text)
    assert events[-1][0] == "done", events
    return events[-1][1]


@pytest.mark.parametrize("route,queries,total", [
    ("general", [], 0), ("direct", [], 1), ("subqueries", ["条件", "流程"], 2),
    ("hyde", ["仅用于搜索的虚构段落"], 2), ("step_back", ["保修政策"], 2)
])
def test_plan(route, queries, total, fake_llm):
    fake_llm.complete = lambda *a, **kw: json.dumps({"route": route, "queries": queries})
    strategy, searches = flow.plan("原问题", fake_llm, "test")
    assert strategy == route and len(searches) == total
    if route in ("step_back", "hyde"):
        assert searches == ["原问题", *queries]


def test_plan_fallback(fake_llm):
    def fail(*a, **kw):
        raise LLMError("unavailable")
    fake_llm.complete = fail
    assert flow.plan("甲？乙？", fake_llm, "test") == ("subqueries", ["甲", "乙"])
    assert flow.plan("保修", fake_llm, "test") == ("direct", ["保修"])


def test_parent_boundaries():
    chunks = TextSplitter(50, 10).split_blocks([
        ParsedBlock("保修到期前请提交申请。" * 25, page_no=1),
        ParsedBlock("客服在两个工作日内处理。", page_no=2),
    ])
    assert len({c.parent_index for c in chunks}) >= 3
    assert chunks[0].parent_index == chunks[1].parent_index
    assert chunks[-1].parent_index != chunks[-2].parent_index
    assert all(len(c.content) <= 50 for c in chunks)


def test_faq_scope_and_negative_feedback(client, auth_headers, fake_llm):
    kb = create_kb(client, auth_headers)["id"]
    other = create_kb(client, auth_headers, "另一个库")["id"]
    for target in (kb, other):
        upload_markdown(client, auth_headers, target, SAMPLE_MARKDOWN)
    question = "保修政策是什么？"
    first = ask(client, auth_headers, kb, question)
    def feedback(done, value):
        mid = done["assistant_message_id"]
        assert client.put(f"/api/chat/messages/{mid}/feedback", headers=auth_headers,
                          json={"feedback": value}).status_code == 200
    feedback(first, "like")
    cached = ask(client, auth_headers, kb, question)
    assert cached["pipeline"]["route"] == "bm25"
    assert ask(client, auth_headers, other, question)["pipeline"]["route"] == "direct"
    feedback(cached, "dislike")
    assert ask(client, auth_headers, kb, question)["pipeline"]["route"] == "direct"


def test_general_and_hyde(client, auth_headers, fake_llm):
    kb = create_kb(client, auth_headers)["id"]
    upload_markdown(client, auth_headers, kb, SAMPLE_MARKDOWN)
    fake_llm.complete = lambda *a, **kw: '{"route":"general","queries":[]}'
    done = ask(client, auth_headers, kb, "你好")
    assert not done["citation_count"] and done["pipeline"]["route"] == "general"
    fake_llm.complete = lambda *a, **kw: '{"route":"hyde","queries":["虚构保修规则"]}'
    done = ask(client, auth_headers, kb, "保修介绍")
    assert done["citation_count"] and done["pipeline"]["queries"] == 2
    assert "虚构保修规则" not in str(fake_llm.last_messages())


def test_hot_questions(client, auth_headers, app_env, fake_llm, monkeypatch, db_session):
    store = {}
    app_env.rag.redis_url = "redis://mock"
    monkeypatch.setattr(faq, "_redis", lambda _: SimpleNamespace(
        get=store.get, setex=lambda k, seconds, value: store.update({k: str(value)})
    ))
    kb = create_kb(client, auth_headers)["id"]
    upload_markdown(client, auth_headers, kb, SAMPLE_MARKDOWN)
    question = "产品购买后免费保修的期限是多少天？"

    def route(text=question):
        return ask(client, auth_headers, kb, text)["pipeline"]["route"]

    assert [route(), route(), route()] == ["direct", "direct", "redis"]
    assert len(fake_llm.calls) == 2
    assert route("请问" + question) == "bm25"
    assert route("产品购买后免费保修的期限是多少年？") == "direct"
    assert not any(question in k or fake_llm.reply in v for k, v in store.items())

    def unavailable(url):
        raise ConnectionError("offline")
    monkeypatch.setattr(faq, "_redis", unavailable)
    assert route() == "bm25"
    chunk = db_session.scalar(select(Chunk).where(Chunk.kb_id == kb))
    assert client.put(f"/api/kb/chunks/{chunk.id}", headers=auth_headers,
                      json={"content": "更新后的保修规则已发布。"}).status_code == 200
    assert route() == "direct"


def test_recall_and_parent_rerank(db_session, app_env, client, auth_headers):
    kb = create_kb(client, auth_headers)["id"]
    upload_markdown(client, auth_headers, kb, SAMPLE_MARKDOWN)
    doc = db_session.scalar(select(Document).where(Document.kb_id == kb))
    rows = [Chunk(document_id=doc.id, kb_id=kb, chunk_index=i+6, content=text,
                  enabled=i != 2, page_no=2 if i == 4 else 1)
            for i, text in enumerate(["保修条款", "条款说明", "停用文本", "维修服务", "隔页文字"])]
    db_session.add_all(rows)
    db_session.commit()
    hits = [RetrievedChunk(c.id, doc.id, kb, "过期向量") for c in rows[:4]]
    assert [p.content for p in flow.parents(db_session, hits, [kb])] == ["保修条款说明", "维修服务"]
    assert flow.parents(db_session, hits, [kb + 1]) == []

    def rank(q, docs, top_n):
        assert q == "原问题" and docs == ["保修条款说明", "维修服务"]
        return [(1, 0.93), (0, 0.7)]
    retriever = SimpleNamespace(settings=app_env, retrieve=lambda **kw: hits,
                                vector_store=None, reranker=SimpleNamespace(rerank=rank))
    path = {}
    result = flow.retrieve(db_session, retriever, "原问题", ["子问题"], [kb], "dense", path)
    assert result[0].content == "维修服务" and path["rerank"] == "ok"

    def fail(*a, **kw):
        raise RerankError("unavailable")
    retriever.reranker.rerank = fail
    result = flow.retrieve(db_session, retriever, "原问题", ["子问题"], [kb], "dense", path)
    assert result[0].content == "保修条款说明" and path["rerank"] == "fallback"

    def no_vectors(**kw):
        raise RetrievalError("unavailable")
    retriever.retrieve = no_vectors
    result = flow.retrieve(db_session, retriever, "维修", ["维修"], [kb], "hybrid", path)
    assert any("维修服务" in item.content for item in result)
    assert path["recall"] == "keyword"
