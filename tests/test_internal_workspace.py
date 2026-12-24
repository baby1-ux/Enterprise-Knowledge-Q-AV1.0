"""内部知识库的跨角色回归测试。"""

from tests.conftest import TEST_PASSWORD, create_kb, fetch_captcha, login_user, register_user, upload_markdown
from tests.test_admin_rbac_api import _create_admin
from tests.test_chat_api import parse_sse


def headers(client, name):
    return {"Authorization": f"Bearer {login_user(client, name)}"}


def test_approval_and_revocation(client, app_env):
    admin = {"Authorization": f"Bearer {_create_admin(client, 'operator')}"}
    app_env.app.require_approval = True
    applicant = register_user(client, "admin")
    assert applicant["status"] == "pending"
    captcha_id, code = fetch_captcha(client)
    login = client.post("/api/auth/login", json={
        "username": "admin", "password": TEST_PASSWORD, "captcha_id": captcha_id, "captcha_code": code,
    })
    assert login.status_code == 400
    assert "审核" in login.json()["message"]
    path = f"/api/admin/users/{applicant['id']}/status"
    assert client.put(path, headers=admin, json={"status": "active"}).is_success
    member = headers(client, "admin")
    assert client.get("/api/auth/me", headers=member).json()["data"]["is_admin"] is False
    assert client.put(path, headers=member, json={"status": "disabled"}).status_code == 403
    self_id = client.get("/api/auth/me", headers=admin).json()["data"]["id"]
    self_path = f"/api/admin/users/{self_id}"
    assert client.put(self_path + "/status", headers=admin, json={"status": "disabled"}).status_code == 403
    assert client.put(self_path + "/roles", headers=admin, json={"role_ids": [2]}).status_code == 403
    for state in ["disabled", "active"]:
        assert client.put(path, headers=admin, json={"status": state}).is_success
        assert client.get("/api/kb/", headers=member).status_code == 401
    assert headers(client, "admin")


def test_grant_visibility_and_owner_protection(client, auth_headers):
    admin = {"Authorization": f"Bearer {_create_admin(client, 'manager')}"}
    register_user(client, "reader")
    member = headers(client, "reader")
    kb = create_kb(client, auth_headers)
    path = f"/api/kb/{kb['id']}"
    info = client.get(f"/api/admin/kb/{kb['id']}/permission", headers=auth_headers).json()["data"]
    role = next(r for r in info["available_roles"] if r["code"] == "viewer")
    assert all(set(o) == {"id", "username"} for o in info["available_users"])
    grants = f"/api/admin/roles/{role['id']}/kbs"
    assert client.get(grants, headers=member).status_code == 403
    assert client.get(grants, headers=admin).json()["data"] == []
    for read in (False, True):
        payload = {"grants": [{"kb_id": kb["id"], "can_read": read, "can_write": True}]}
        assert client.put(grants, headers=admin, json=payload).is_success
        assert client.put(path, headers=member, json={"name": "修改"}).status_code == 404
        assert client.put(path, headers=auth_headers, json={"visibility": "role"}).is_success
        assert bool(client.get("/api/kb/", headers=member).json()["data"]) == read
        if read:
            assert client.put(path, headers=member, json={"name": "更新"}).is_success
            assert client.delete(path, headers=member).status_code == 403
        assert client.put(path, headers=auth_headers, json={"visibility": "private"}).is_success


def test_favorite_citations_and_revoked_history(client, auth_headers, app_env):
    app_env.llm.provider = "extractive"
    app_env.llm.api_key = ""
    user = register_user(client, "reader")
    member = headers(client, "reader")
    kb = create_kb(client, auth_headers)
    doc = upload_markdown(client, auth_headers, kb["id"], "差旅报销应在十天内申请，附发票。")
    fav = f"/api/system/favorites/{doc['id']}"
    perm = f"/api/admin/kb/{kb['id']}/permission"
    assert client.put(fav, headers=member).status_code == 404
    payload = {"member_grants": [{"user_id": user["id"], "can_read": True}]}
    assert client.put(perm, headers=auth_headers, json=payload).is_success
    for _ in range(2):
        assert client.put(fav, headers=member).is_success
    url = "/api/system/documents?favorites=true"
    assert len(client.get(url, headers=member).json()["data"]) == 1
    assert client.get(url, headers=auth_headers).json()["data"] == []
    session = client.post("/api/chat/sessions", headers=member, json={"kb_ids": [kb["id"]]}).json()["data"]
    chat = f"/api/chat/sessions/{session['id']}"
    req = {"session_id": session["id"], "question": "差旅报销交什么？"}
    events = dict(parse_sse(client.post("/api/chat/stream", headers=member, json=req).text))
    assert "十天" in events["done"]["answer"]
    chunk = events["retrieval"]["chunks"][0]["chunk_id"]
    link = f"/api/kb/documents/{doc['id']}/chunks?focus={chunk}"
    assert client.get(link, headers=member).json()["data"]["can_write"] is False
    assert "十天" in client.get(chat + "/export", headers=member).text
    assert client.put(perm, headers=auth_headers, json={"member_grants": [
        {"user_id": user["id"], "can_read": False, "can_write": True}
    ]}).is_success
    assert client.get(url, headers=member).json()["data"] == []
    assert client.get(link, headers=member).status_code == 404
    for suffix in ["/export", "/messages"]:
        assert "十天" not in client.get(chat + suffix, headers=member).text
    events = dict(parse_sse(client.post("/api/chat/stream", headers=member, json=req).text))
    assert "retrieval" not in events
    assert "十天" not in events["done"]["answer"]


def test_offline_index_recovery(client, auth_headers, app_env):
    from app.services.vector_store import get_vector_store, reset_vector_store
    from app.services.retriever import Retriever
    from scripts.dev_local import prepare

    kb = create_kb(client, auth_headers)
    doc = upload_markdown(client, auth_headers, kb["id"], "请假须提前申请。")
    path = f"/api/kb/documents/{doc['id']}/chunks"
    cid = client.get(path, headers=auth_headers).json()["data"]["items"][0]["id"]
    for enabled in (False, True):
        assert client.put(f"/api/kb/chunks/{cid}/enabled", headers=auth_headers, json={"enabled": enabled}).is_success
        reset_vector_store()
        prepare(app_env)
        result = Retriever(app_env, vector_store=get_vector_store(app_env)).retrieve("请假", [kb["id"]])
        assert bool(result) == enabled
