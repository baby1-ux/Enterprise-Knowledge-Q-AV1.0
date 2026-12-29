"""管理员 Excel 导入、覆盖规则、问答优先级和权限隔离。"""

from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app.db.models import KnowledgeBase, StandardQA
from app.core.errors import ValidationError
from app.services.standard_qa import parse_excel, template
from tests.conftest import SAMPLE_MARKDOWN, create_kb, upload_markdown
from tests.test_admin_rbac_api import _create_admin
from tests.test_chat_api import parse_sse


@pytest.fixture()
def admin(client):
    return {"Authorization": f"Bearer {_create_admin(client, 'faqadmin')}"}


def workbook(*rows):
    book = load_workbook(BytesIO(template()))
    for row in rows:
        book.active.append(row)
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def send(client, headers, kb, content, overwrite=False, name="问答.xlsx"):
    return client.post(f"/api/admin/kb/{kb}/standard-qa/import", headers=headers,
                       files={"file": (name, content)}, data={"overwrite": str(overwrite)})


def ask(client, headers, ids, question):
    sid = client.post("/api/chat/sessions", headers=headers, json={}).json()["data"]["id"]
    events = parse_sse(client.post("/api/chat/stream", headers=headers, json={
        "session_id": sid, "kb_ids": ids, "question": question
    }).text)
    assert events[-1][0] == "done", events
    return sid, events[-1][1]


def test_row_limit_does_not_silently_truncate():
    rows = [(f"问题{i}", "答") for i in range(1000)]
    assert len(parse_excel(workbook(*rows))) == 1000
    with pytest.raises(ValidationError, match="1000"):
        parse_excel(workbook(*rows, (), ("超出范围", "答")))


def test_admin_and_template(client, admin, auth_headers):
    path = "/api/admin/standard-qa/template"
    kb = create_kb(client, auth_headers)["id"]
    assert client.get(path, headers=auth_headers).status_code == 403
    assert send(client, auth_headers, kb, workbook(("题", "答"))).status_code == 403
    response = client.get(path, headers=admin)
    assert response.status_code == 200
    assert list(load_workbook(BytesIO(response.content)).active.values) == [("问题", "标准答案")]
    assert send(client, admin, kb, response.content).status_code == 400
    assert send(client, admin, kb, b"broken").status_code == 400
    assert send(client, admin, kb, workbook(("题", "答")), name="a.xls").status_code == 400
    assert send(client, admin, 9999, workbook(("题", "答"))).status_code == 404


def test_atomic_validation(client, admin, db_session):
    kb = create_kb(client, admin)["id"]
    data = workbook(("有效", "内容"), ("有效？", "重复"), ("缺答案", None), (), ("公式", "=1+1"))
    response = send(client, admin, kb, data)
    assert response.status_code == 400
    assert [e["row"] for e in response.json()["data"]["errors"]] == [3, 4, 6]
    assert not db_session.scalar(select(StandardQA.id))


def test_precedes_auto_faq_and_updates(client, admin, auth_headers, fake_llm):
    kb = create_kb(client, auth_headers)["id"]
    upload_markdown(client, auth_headers, kb, SAMPLE_MARKDOWN)
    question = "产品保修期是多久？"
    for _ in range(2):
        ask(client, auth_headers, [kb], question)
    assert ask(client, auth_headers, [kb], question)[1]["pipeline"]["route"] == "bm25"
    data = workbook((question, "两年"), ("联系电话", "01234"))
    assert send(client, admin, kb, data).json()["data"] == {"created": 2, "updated": 0, "skipped": 0}
    update = workbook((question, "三年"), ("联系电话", "01234"))
    assert send(client, admin, kb, update).json()["data"]["skipped"] == 2
    assert ask(client, auth_headers, [kb], "请问产品保修期是多久")[1]["answer"] == "两年"
    assert send(client, admin, kb, update, True).json()["data"] == {"created": 0, "updated": 1, "skipped": 1}
    sid, done = ask(client, auth_headers, [kb], question)
    assert done["answer"] == "三年" and done["pipeline"] == {"route": "standard"}
    assert len(fake_llm.calls) == 2
    history = client.get(f"/api/chat/sessions/{sid}/messages", headers=auth_headers).json()["data"]
    assert history[-1]["citations"][0]["standard_id"]
    assert client.get("/api/kb/", headers=auth_headers).json()["data"][0]["standard_count"] == 2


def test_multikb_revocation_and_no_model(client, admin, auth_headers, db_session, fake_llm):
    first = create_kb(client, auth_headers, "甲库")["id"]
    second = create_kb(client, admin, "乙库")["id"]
    for kb, answer in [(first, "甲规则"), (second, "乙规则")]:
        assert send(client, admin, kb, workbook(("期限", answer))).status_code == 200
    assert ask(client, auth_headers, [first, second], "期限")[1]["answer"] == "甲规则"
    kb = db_session.get(KnowledgeBase, second)
    kb.visibility = "all"
    db_session.commit()
    sid, done = ask(client, auth_headers, [first, second], "期限")
    assert done["citation_count"] == 2 and "甲规则" in done["answer"] and "乙规则" in done["answer"]
    kb.visibility = "private"
    db_session.commit()
    messages = client.get(f"/api/chat/sessions/{sid}/messages", headers=auth_headers).json()["data"]
    assert [m["role"] for m in messages] == ["user"]
    assert not fake_llm.calls
