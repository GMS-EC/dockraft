from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import db
from app.core.instance_registry import instance_registry
from app.main import app


@pytest.fixture()
def multi_env(tmp_path: Path):
    orig_db = db.db_path
    orig_multi_user = settings.multi_user
    orig_instances_dir = settings.instances_dir
    orig_data_dir = settings._default_data_dir
    orig_backups_dir = settings._default_backups_dir
    orig_pwd = settings.admin_password
    orig_user = settings.admin_user

    data_dir = tmp_path / "default_data"
    backups_dir = tmp_path / "default_backups"
    instances_dir = tmp_path / "instances"
    data_dir.mkdir(parents=True, exist_ok=True)
    backups_dir.mkdir(parents=True, exist_ok=True)
    instances_dir.mkdir(parents=True, exist_ok=True)

    db.rebind(tmp_path / "dockraft.db")
    settings.multi_user = True
    settings.instances_dir = instances_dir
    settings._default_data_dir = data_dir
    settings._default_backups_dir = backups_dir
    settings.admin_user = "admin"
    settings.admin_password = "AdminSecretPassword123!"
    db.bootstrap_and_migrate(settings)
    instance_registry.ensure_all_loaded()

    yield tmp_path

    for iid in list(instance_registry.list_loaded_ids()):
        if iid != "default":
            instance_registry.remove(iid)
    settings.multi_user = orig_multi_user
    settings.instances_dir = orig_instances_dir
    settings._default_data_dir = orig_data_dir
    settings._default_backups_dir = orig_backups_dir
    settings.admin_password = orig_pwd
    settings.admin_user = orig_user
    db.rebind(orig_db)


def test_subuser_rbac_lifecycle_and_route_isolation(multi_env, monkeypatch):
    with TestClient(app) as admin_client:
        assert admin_client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "AdminSecretPassword123!"},
        ).status_code == 200

        r_owner = admin_client.post(
            "/api/admin/users",
            json={"username": "srvowner", "password": "Password123!", "role": "client"},
        )
        r_other = admin_client.post(
            "/api/admin/users",
            json={"username": "othercli", "password": "Password123!", "role": "client"},
        )
        owner_id = r_owner.json()["user"]["id"]
        other_id = r_other.json()["user"]["id"]

        r_s1 = admin_client.post(
            "/api/admin/instances",
            json={
                "name": "Owner Server A",
                "owner_id": owner_id,
                "mc_port": 25621,
                "billing_amount": 19.99,
                "billing_status": "active",
                "next_billing_date": "2026-12-31",
            },
        )
        r_s2 = admin_client.post(
            "/api/admin/instances",
            json={"name": "Other Server B", "owner_id": other_id, "mc_port": 25622},
        )
        s1_id = r_s1.json()["instance"]["id"]
        s2_id = r_s2.json()["instance"]["id"]

    # Owner invites existing user `othercli` with only console + power permissions
    with TestClient(app) as owner_client:
        assert owner_client.post(
            "/api/auth/login",
            json={"username": "srvowner", "password": "Password123!"},
        ).status_code == 200

        r_add = owner_client.post(
            "/api/server/members",
            headers={"X-Dockraft-Instance": s1_id},
            json={"username": "othercli", "permissions": ["console", "power"]},
        )
        assert r_add.status_code == 200
        assert r_add.json()["member"]["permissions"] == ["console", "power"]

        # Owner can also create a brand-new sub-user inline (must be created as role=client)
        r_create = owner_client.post(
            "/api/server/members",
            headers={"X-Dockraft-Instance": s1_id},
            json={
                "username": "newmod",
                "permissions": ["backups"],
                "create_if_missing": True,
                "password": "ModPassword123!",
                "full_name": "Mod Nuevo",
            },
        )
        assert r_create.status_code == 200
        newmod_user = db.get_user_by_username("newmod")
        assert newmod_user is not None
        assert newmod_user["role"] == "client"

    # Mock start/send_command on s1 runtime so power/console calls don't spawn real Java
    rt1 = instance_registry.get(s1_id)
    monkeypatch.setattr(rt1.process_manager, "start_server", AsyncMock(return_value={"status": "success"}))
    monkeypatch.setattr(rt1.process_manager, "send_command", AsyncMock(return_value={"status": "success"}))

    # Sub-user `othercli` logs in: sees s1_id as member (with billing stripped), allowed on power/console, 403 elsewhere
    with TestClient(app) as member_client:
        assert member_client.post(
            "/api/auth/login",
            json={"username": "othercli", "password": "Password123!"},
        ).status_code == 200

        insts = member_client.get("/api/instances").json()["instances"]
        s1_row = next(x for x in insts if x["id"] == s1_id)
        assert s1_row["access_role"] == "member"
        assert s1_row["permissions"] == ["console", "power"]
        assert s1_row["billing_amount"] == 0.0
        assert s1_row["billing_status"] == ""
        assert s1_row["next_billing_date"] == ""

        # Allowed endpoints
        assert member_client.get("/api/server/status", headers={"X-Dockraft-Instance": s1_id}).status_code == 200
        assert member_client.post("/api/server/start", headers={"X-Dockraft-Instance": s1_id}).status_code == 200
        assert member_client.post(
            "/api/server/command",
            headers={"X-Dockraft-Instance": s1_id},
            json={"command": "say hi"},
        ).status_code == 200

        # Blocked endpoints (403)
        assert member_client.get("/api/files/list", headers={"X-Dockraft-Instance": s1_id}).status_code == 403
        assert member_client.get("/api/backups/list", headers={"X-Dockraft-Instance": s1_id}).status_code == 403
        assert member_client.get("/api/tasks", headers={"X-Dockraft-Instance": s1_id}).status_code == 403
        assert member_client.get("/api/players", headers={"X-Dockraft-Instance": s1_id}).status_code == 403
        assert member_client.get("/api/server/properties", headers={"X-Dockraft-Instance": s1_id}).status_code == 403
        assert member_client.post("/api/config", headers={"X-Dockraft-Instance": s1_id}, json={"max_ram": "1G"}).status_code == 403
        assert member_client.get("/api/installer/update-info", headers={"X-Dockraft-Instance": s1_id}).status_code == 403
        assert member_client.get("/api/server/members", headers={"X-Dockraft-Instance": s1_id}).status_code == 403
        assert member_client.post("/api/server/delete", headers={"X-Dockraft-Instance": s1_id}).status_code == 403
        assert member_client.post("/api/activity/clear", headers={"X-Dockraft-Instance": s1_id}).status_code == 403
        assert member_client.post("/api/metrics/reset", headers={"X-Dockraft-Instance": s1_id}).status_code == 403
        assert member_client.post("/api/server/import", headers={"X-Dockraft-Instance": s1_id}).status_code == 403

    # Owner grants `files` permission to othercli -> /api/files/list succeeds (200)
    with TestClient(app) as owner_client:
        assert owner_client.post(
            "/api/auth/login",
            json={"username": "srvowner", "password": "Password123!"},
        ).status_code == 200
        r_upd = owner_client.put(
            f"/api/server/members/{other_id}",
            headers={"X-Dockraft-Instance": s1_id},
            json={"permissions": ["console", "power", "files"]},
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["member"]["permissions"] == ["console", "power", "files"]

    with TestClient(app) as member_client:
        assert member_client.post(
            "/api/auth/login",
            json={"username": "othercli", "password": "Password123!"},
        ).status_code == 200
        assert member_client.get("/api/files/list", headers={"X-Dockraft-Instance": s1_id}).status_code == 200

    # Owner revokes othercli -> immediately 403 and removed from /api/instances
    with TestClient(app) as owner_client:
        assert owner_client.post(
            "/api/auth/login",
            json={"username": "srvowner", "password": "Password123!"},
        ).status_code == 200
        r_del = owner_client.delete(
            f"/api/server/members/{other_id}",
            headers={"X-Dockraft-Instance": s1_id},
        )
        assert r_del.status_code == 200

    with TestClient(app) as member_client:
        assert member_client.post(
            "/api/auth/login",
            json={"username": "othercli", "password": "Password123!"},
        ).status_code == 200
        assert member_client.get("/api/server/status", headers={"X-Dockraft-Instance": s1_id}).status_code == 403
        inst_ids = [x["id"] for x in member_client.get("/api/instances").json()["instances"]]
        assert s1_id not in inst_ids
        assert s2_id in inst_ids


def test_subuser_websocket_permissions(multi_env, monkeypatch):
    from starlette.websockets import WebSocketDisconnect

    with TestClient(app) as admin_client:
        assert admin_client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "AdminSecretPassword123!"},
        ).status_code == 200
        u_own = admin_client.post("/api/admin/users", json={"username": "wsown", "password": "Password123!", "role": "client"}).json()["user"]["id"]
        u_bak = admin_client.post("/api/admin/users", json={"username": "wsbak", "password": "Password123!", "role": "client"}).json()["user"]["id"]
        u_pwr = admin_client.post("/api/admin/users", json={"username": "wspwr", "password": "Password123!", "role": "client"}).json()["user"]["id"]

        sid = admin_client.post("/api/admin/instances", json={"name": "WS Srv", "owner_id": u_own, "mc_port": 25625}).json()["instance"]["id"]
        db.upsert_instance_member(sid, u_bak, ["backups"])
        db.upsert_instance_member(sid, u_pwr, ["power"])

    rt = instance_registry.get(sid)
    cmd_mock = AsyncMock()
    monkeypatch.setattr(rt.process_manager, "send_command", cmd_mock)

    # Member with only `backups` is rejected on /ws/console (4003)
    with TestClient(app) as c_bak:
        assert c_bak.post("/api/auth/login", json={"username": "wsbak", "password": "Password123!"}).status_code == 200
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with c_bak.websocket_connect(f"/ws/console?instance={sid}"):
                pass
        assert exc_info.value.code == 4003

    # Member with `power` (no `console`) can connect to watch status, but console command messages are ignored
    with TestClient(app) as c_pwr:
        assert c_pwr.post("/api/auth/login", json={"username": "wspwr", "password": "Password123!"}).status_code == 200
        with c_pwr.websocket_connect(f"/ws/console?instance={sid}") as ws:
            init_msg = ws.receive_json()
            assert init_msg["type"] == "init"
            ws.send_json({"type": "command", "command": "op wspwr"})
            ws.send_json({"type": "ping"})
            pong = ws.receive_json()
            if pong.get("type") == "stats":
                pong = ws.receive_json()
            assert pong["type"] == "pong"
        assert cmd_mock.await_count == 0
