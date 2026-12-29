"""跨库调研 Agent 的离线、模型规划、补查和权限回归。"""

from app.services.research_agent import plan_questions
from app.services.retriever import RetrievalError, Retriever
from tests.conftest import create_kb, login_user, register_user, upload_markdown
from tests.test_chat_api import parse_sse


def ask(client, headers, ids, question):
    session = client.post("/api/chat/sessions", headers=headers, json={"kb_ids": ids}).json()["data"]
    response = client.post("/api/chat/stream", headers=headers, json={
        "session_id": session["id"], "kb_ids": ids, "question": question, "research": True,
    })
    events = parse_sse(response.text)
    assert events[0][0] == "start" and events[-1][0] == "done", events
    assert "".join(data["content"] for event, data in events if event == "delta") == events[-1][1]["answer"]
    return f"/api/chat/sessions/{session['id']}", events


def test_offline_report_and_history(client, app_env, auth_headers):
    app_env.llm.provider = "extractive"
    app_env.llm.api_key = ""
    hr = create_kb(client, auth_headers, "人事")["id"]
    it = create_kb(client, auth_headers, "技术支持")["id"]
    upload_markdown(client, auth_headers, hr, "入职当天携带身份证。入职培训在周一。", "入职.md")
    upload_markdown(client, auth_headers, it, "通过服务台申请 VPN 权限。", "远程办公.md")
    path, events = ask(client, auth_headers, [hr, it], "入职带什么？如何申请 VPN 权限？如何申请宠物补贴？")
    data = dict(events)
    assert data["agent"]["planner"] == "rules"
    steps = data["agent"]["steps"]
    assert [s["status"] for s in steps] == ["found", "found", "missing"]
    assert [s["refs"] for s in steps] == [[1], [2], []]
    assert any(payload["steps"][2]["status"] == "retrying" for name, payload in events if name == "agent")
    assert [c["kb_id"] for c in data["retrieval"]["chunks"]] == [hr, it]
    answer = data["done"]["answer"]
    assert "身份证" in answer and "服务台" in answer and "未找到匹配原文" in answer
    history = client.get(path + "/messages", headers=auth_headers).json()["data"]
    assert history[-1]["research"] == data["agent"]
    assert history[-1]["content"] == answer
    assert answer in client.get(path + "/export", headers=auth_headers).text


def test_model_planning_deduplicates_chunk_references(client, auth_headers, fake_llm, monkeypatch):
    kb = create_kb(client, auth_headers)["id"]
    upload_markdown(client, auth_headers, kb, "设备领用请带工牌。设备归还前请备份。")
    monkeypatch.setattr(fake_llm, "complete", lambda *args, **kwargs: '["设备领用","设备归还","设备归还"]')
    path, events = ask(client, auth_headers, [kb], "设备领用与归还的注意事项")
    data = dict(events)
    assert data["agent"]["planner"] == "model"
    assert [s["refs"] for s in data["agent"]["steps"]] == [[1], [1]]
    assert data["done"]["citation_count"] == 1
    assert "工牌" in data["done"]["answer"] and "备份" in data["done"]["answer"]
    # 同一会话下一轮不传 research 时仍按普通问答处理。
    response = client.post("/api/chat/stream", headers=auth_headers, json={
        "session_id": int(path.split("/")[-1]), "question": "普通问题",
    })
    ordinary = dict(parse_sse(response.text))
    assert "agent" not in ordinary and ordinary["done"]["answer"] == fake_llm.reply


def test_keyword_retry_respects_permissions_and_disabled_chunks(client, auth_headers, fake_llm, monkeypatch):
    selected = create_kb(client, auth_headers, "已选")["id"]
    other = create_kb(client, auth_headers, "未选")["id"]
    upload_markdown(client, auth_headers, selected, "差旅报销请提供发票。")
    disabled = upload_markdown(client, auth_headers, selected, "差旅报销旧规则。", "停用.md")
    url = f"/api/kb/documents/{disabled['id']}/chunks"
    cid = client.get(url, headers=auth_headers).json()["data"]["items"][0]["id"]
    assert client.put(f"/api/kb/chunks/{cid}/enabled", headers=auth_headers, json={"enabled": False}).is_success
    upload_markdown(client, auth_headers, other, "差旅报销未选规则。")
    register_user(client, "another")
    private_headers = {"Authorization": f"Bearer {login_user(client, 'another')}"}
    private = create_kb(client, private_headers, "私有")["id"]
    upload_markdown(client, private_headers, private, "差旅报销保密规则。")

    def unavailable(self, **kwargs):
        assert kwargs["kb_ids"] == [selected]
        raise RetrievalError("unavailable")

    monkeypatch.setattr(Retriever, "retrieve", unavailable)
    path, events = ask(client, auth_headers, [selected, private], "差旅报销；宠物托管")
    data = dict(events)
    assert data["agent"]["planner"] == "rules"  # 假模型返回非 JSON，自动退回规则
    assert [s["status"] for s in data["agent"]["steps"]] == ["found", "failed"]
    assert data["agent"]["steps"][0]["retried"]
    assert data["retrieval"]["chunks"][0]["score"] is None
    assert "发票" in data["done"]["answer"] and "规则" not in str(events)
    assert "关键词补查" in client.get(path + "/export", headers=auth_headers).text


def test_research_without_scope_or_over_limit(client, auth_headers, fake_llm, monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("没有可用范围时不应调用模型或检索")

    monkeypatch.setattr(fake_llm, "complete", unexpected)
    monkeypatch.setattr(Retriever, "retrieve", unexpected)
    _, events = ask(client, auth_headers, [], "差旅报销")
    assert "先选择" in dict(events)["done"]["answer"]
    assert "retrieval" not in dict(events)
    kb = create_kb(client, auth_headers)["id"]
    monkeypatch.setattr(fake_llm, "complete", lambda *args, **kwargs: '["一","二","三","四","五"]')
    _, events = ask(client, auth_headers, [kb], "入职；考勤；报销；请假；培训")
    assert "分批" in dict(events)["done"]["answer"]
    assert plan_questions("请假？请假？差旅报销", None, "") == ("rules", ["请假", "差旅报销"])


def test_revocation_hides_research_and_references(client, app_env, auth_headers):
    app_env.llm.provider = "extractive"
    kb = create_kb(client, auth_headers)["id"]
    upload_markdown(client, auth_headers, kb, "通过服务台申请 VPN 权限。")
    user = register_user(client, "researcher")
    member = {"Authorization": f"Bearer {login_user(client, 'researcher')}"}
    permissions = f"/api/admin/kb/{kb}/permission"
    grant = {"user_id": user["id"], "can_read": True}
    assert client.put(permissions, headers=auth_headers, json={"member_grants": [grant]}).is_success
    path, events = ask(client, member, [kb], "如何申请 VPN 权限？")
    assert "服务台" in dict(events)["done"]["answer"]
    grant["can_read"] = False
    assert client.put(permissions, headers=auth_headers, json={"member_grants": [grant]}).is_success
    history = client.get(path + "/messages", headers=member).json()["data"]
    assert [m["role"] for m in history] == ["user"]
    assert "服务台" not in client.get(path + "/export", headers=member).text
