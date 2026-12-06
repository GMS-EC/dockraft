import json
import types
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import db
from app.core.instance_registry import instance_registry
from app.core.security import create_session_token, verify_session_token
from app.main import app


@pytest.fixture()
def multi_env(tmp_path: Path):
    """Configures an isolated SQLite DB and multi-user environment for each test."""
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

    # Cleanup non-default runtimes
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


def test_legacy_json_migration_idempotent(tmp_path: Path):
    data_dir = tmp_path / "legacy_data"
    backups_dir = tmp_path / "legacy_backups"
    state_dir = tmp_path / "state"
    data_dir.mkdir(parents=True)
    backups_dir.mkdir(parents=True)
    state_dir.mkdir(parents=True)

    (data_dir / "dockraft_config.json").write_text(json.dumps({"server_name": "MigratedCraft", "max_ram": "4G"}), encoding="utf-8")
    (data_dir / "tasks.json").write_text(json.dumps([{"id": "t1", "name": "Backup", "action": "backup", "created_at": "2026-01-01 00:00:00"}]), encoding="utf-8")
    (data_dir / "activity_logs.json").write_text(json.dumps([{"timestamp": "2026-01-01 00:00:00", "iso": "2026-01-01T00:00:00", "created_at": 1700000000.0, "category": "server", "action": "Boot", "details": "ok", "user": "admin", "status": "success"}]), encoding="utf-8")
    (data_dir / "webhooks.json").write_text(json.dumps({"discord": {"enabled": True, "webhook_url": "https://example.com/hook"}}), encoding="utf-8")
    (data_dir / "dockraft_players.json").write_text(json.dumps({"Steve": {"last_connection": "2026-01-01", "last_timestamp": 1700000000.0}}), encoding="utf-8")
    (state_dir / ".revoked_tokens.json").write_text(json.dumps(["123:abc:def:sig"]), encoding="utf-8")

    orig_db = db.db_path
    try:
        db.rebind(tmp_path / "mig.db")
        fake_settings = types.SimpleNamespace(
            admin_user="admin",
            admin_password="pw",
            _default_data_dir=data_dir,
            _default_backups_dir=backups_dir,
            data_dir=data_dir,
            backups_dir=backups_dir,
            panel_state_dir=state_dir,
            _default_runtime_config={"max_ram": "2G"},
            get_instance_label=lambda: "MigratedCraft",
            get_configured_mc_port=lambda: 25565,
        )
        db.bootstrap_and_migrate(fake_settings)
        # Run a second time to verify idempotency
        db.bootstrap_and_migrate(fake_settings)

        assert db.get_instance_runtime_config("default")["server_name"] == "MigratedCraft"
        assert len(db.load_tasks("default")) == 1
        assert len(db.load_activity_logs("default")) == 1
        assert db.get_webhooks("default")["discord"]["enabled"] is True
        assert "Steve" in db.load_players("default")
        assert "123:abc:def:sig" in db.load_revoked_tokens()
    finally:
        db.rebind(orig_db)


def test_multi_user_rbac_and_token_version_revocation(multi_env):
    with TestClient(app) as client:
        # Admin login
        res = client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"})
        assert res.status_code == 200
        assert res.json()["user"]["role"] == "admin"

        # Create client user
        res = client.post("/api/admin/users", json={
            "username": "juan",
            "password": "JuanPassword123!",
            "role": "client",
            "notes": "Friend server"
        })
        assert res.status_code == 201
        juan_id = res.json()["user"]["id"]

        # Admin creates an instance for Juan
        res = client.post("/api/admin/instances", json={
            "name": "Cobblemon Juan",
            "owner_id": juan_id,
            "mc_port": 25566,
            "display_address": "juan.gl.joinmc.link:12345",
            "max_ram_mb": 4096,
            "max_cpu_cores": 2,
            "max_disk_gb": 15.0,
            "max_backups": 4
        })
        assert res.status_code == 201
        inst_id = res.json()["instance"]["id"]
        assert inst_id == "cobblemon-juan"

        # Client logs in on a separate client session
        with TestClient(app) as juan_client:
            r_login = juan_client.post("/api/auth/login", json={"username": "juan", "password": "JuanPassword123!"})
            assert r_login.status_code == 200
            assert r_login.json()["user"]["role"] == "client"

            # Client cannot call admin endpoints
            assert juan_client.get("/api/admin/users").status_code == 403
            assert juan_client.get("/api/admin/instances").status_code == 403

            # Client can list only their own instances
            r_list = juan_client.get("/api/instances")
            assert r_list.status_code == 200
            ids = [i["id"] for i in r_list.json()["instances"]]
            assert ids == ["cobblemon-juan"]

            # Admin resets Juan's password -> token_version bumps -> Juan's cookie is immediately invalid
            r_reset = client.put(f"/api/admin/users/{juan_id}", json={"password": "NewJuanPassword456!"})
            assert r_reset.status_code == 200
            assert juan_client.get("/api/auth/status").status_code == 401


def test_instance_isolation_quotas_port_locks_and_suspension(multi_env):
    with TestClient(app) as admin_client:
        admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"})

        u1 = admin_client.post("/api/admin/users", json={"username": "alice", "password": "AlicePass123!", "role": "client"}).json()["user"]
        u2 = admin_client.post("/api/admin/users", json={"username": "bob", "password": "BobPass123!", "role": "client"}).json()["user"]

        inst_a = admin_client.post("/api/admin/instances", json={
            "name": "Server Alice",
            "id": "inst-a",
            "owner_id": u1["id"],
            "mc_port": 25570,
            "display_address": "alice.playit.gg:25570",
            "max_ram_mb": 2048,
            "max_cpu_cores": 2,
            "max_disk_gb": 5.0,
            "max_backups": 3
        }).json()["instance"]
        inst_b = admin_client.post("/api/admin/instances", json={
            "name": "Server Bob",
            "id": "inst-b",
            "owner_id": u2["id"],
            "mc_port": 25571,
            "display_address": "bob.playit.gg:25571",
            "max_ram_mb": 2048,
            "max_cpu_cores": 2,
            "max_disk_gb": 5.0,
            "max_backups": 3
        }).json()["instance"]
        assert inst_a["id"] == "inst-a" and inst_b["id"] == "inst-b"

        with TestClient(app) as alice_client:
            alice_client.post("/api/auth/login", json={"username": "alice", "password": "AlicePass123!"})

            # Alice can write a file in inst-a, cannot access inst-b
            r_save = alice_client.post(
                "/api/files/save",
                headers={"X-Dockraft-Instance": "inst-a"},
                json={"path": "notes.txt", "content": "alice-only"},
            )
            assert r_save.status_code == 200
            assert alice_client.get("/api/files/list", headers={"X-Dockraft-Instance": "inst-b"}).status_code == 403

            # WebSocket isolation: Alice rejected on inst-b with close code 4003
            with pytest.raises(Exception):
                with alice_client.websocket_connect("/ws/console?instance=inst-b"):
                    pass

            # Quota lock: Alice cannot raise max_ram, cpu_cores, or disk_limit_gb above admin limits
            assert alice_client.post(
                "/api/config",
                headers={"X-Dockraft-Instance": "inst-a"},
                json={"max_ram": "8G"},
            ).status_code == 403
            assert alice_client.post(
                "/api/config",
                headers={"X-Dockraft-Instance": "inst-a"},
                json={"cpu_cores": 8},
            ).status_code == 403
            assert alice_client.post(
                "/api/config",
                headers={"X-Dockraft-Instance": "inst-a"},
                json={"disk_limit_gb": 50},
            ).status_code == 403

            # Port lock: Alice cannot change server-port in properties or raw properties or file editor
            assert alice_client.post(
                "/api/server/properties",
                headers={"X-Dockraft-Instance": "inst-a"},
                json={"server-port": "25599"},
            ).status_code == 403
            assert alice_client.post(
                "/api/server/properties/raw",
                headers={"X-Dockraft-Instance": "inst-a"},
                json={"content": "server-port=25599\nmotd=Hack\n"},
            ).status_code == 403
            assert alice_client.post(
                "/api/files/save",
                headers={"X-Dockraft-Instance": "inst-a"},
                json={"path": "server.properties", "content": "server-port=25599\n"},
            ).status_code == 403

            # Suspension: Admin suspends inst-a -> Alice blocked on mutations
            assert admin_client.post("/api/admin/instances/inst-a/suspend", json={"suspended": True}).status_code == 200
            assert alice_client.post(
                "/api/config",
                headers={"X-Dockraft-Instance": "inst-a"},
                json={"server_name": "Changed"},
            ).status_code == 403
            # Admin can still unsuspend
            assert admin_client.post("/api/admin/instances/inst-a/suspend", json={"suspended": False}).status_code == 200


def test_default_multi_instance_without_multi_user(tmp_path: Path):
    orig_db = db.db_path
    orig_multi_user = settings.multi_user
    orig_instances_dir = settings.instances_dir
    orig_pwd = settings.admin_password
    try:
        db.rebind(tmp_path / "single_user_multi_inst.db")
        settings.multi_user = False
        settings.instances_dir = tmp_path / "instances"
        settings.admin_password = "ClassicPass123!"
        db.bootstrap_and_migrate(settings)

        tok = create_session_token()
        assert len(tok.split(":")) == 4
        assert verify_session_token(tok) is True
        with TestClient(app) as client:
            assert client.post("/api/auth/login", json={"username": "admin", "password": "ClassicPass123!"}).status_code == 200
            # Multi-user endpoints remain gated when MULTI_USER=false
            assert client.get("/api/admin/users").status_code == 403
            assert client.post("/api/admin/users", json={"username": "bob", "password": "BobPass123!"}).status_code == 403
            # Admin can still create & manage multiple instances by default
            r_inst = client.post("/api/admin/instances", json={"name": "Survival 2", "mc_port": 25580})
            assert r_inst.status_code == 201
            inst_id = r_inst.json()["instance"]["id"]
            assert any(i["id"] == inst_id for i in client.get("/api/admin/instances").json()["instances"])
            assert client.delete(f"/api/admin/instances/{inst_id}").status_code == 200
            instance_registry.remove(inst_id)
    finally:
        settings.multi_user = orig_multi_user
        settings.instances_dir = orig_instances_dir
        settings.admin_password = orig_pwd
        db.rebind(orig_db)


def test_hub_and_server_view_modes(tmp_path: Path):
    import re as _re
    orig_db = db.db_path
    orig_multi_user = settings.multi_user
    orig_pwd = settings.admin_password
    try:
        db.rebind(tmp_path / "hub_views.db")
        settings.admin_password = "HubPassword123!"
        db.bootstrap_and_migrate(settings)

        # 1. MULTI_USER=false: Hub view hides Users tab, Server view activates console + back button
        settings.multi_user = False
        with TestClient(app) as client:
            assert client.post("/api/auth/login", json={"username": "admin", "password": "HubPassword123!"}).status_code == 200
            r_hub = client.get("/")
            assert r_hub.status_code == 200
            assert 'data-view-mode="hub"' in r_hub.text
            assert 'id="nav-hub-group"' in r_hub.text
            assert 'id="tab-hub-servers"' in r_hub.text
            assert 'id="tab-btn-hub-playit"' in r_hub.text
            assert 'id="tab-btn-hub-users"' not in r_hub.text
            assert 'id="btn-back-to-hub"' in r_hub.text
            ids_hub = _re.findall(r'\bid="([^"]+)"', r_hub.text)
            assert {i for i in ids_hub if ids_hub.count(i) > 1} == set()

            r_srv = client.get("/?server=default")
            assert r_srv.status_code == 200
            assert 'data-view-mode="server"' in r_srv.text
            assert 'id="nav-server-group"' in r_srv.text
            assert 'id="btn-back-to-hub"' in r_srv.text
            ids_srv = _re.findall(r'\bid="([^"]+)"', r_srv.text)
            assert {i for i in ids_srv if ids_srv.count(i) > 1} == set()

        # 2. MULTI_USER=true: Hub view exposes Users tab for admin
        settings.multi_user = True
        with TestClient(app) as client:
            assert client.post("/api/auth/login", json={"username": "admin", "password": "HubPassword123!"}).status_code == 200
            r_hub_mu = client.get("/")
            assert r_hub_mu.status_code == 200
            assert 'id="tab-btn-hub-users"' in r_hub_mu.text
            assert 'id="tab-hub-users"' in r_hub_mu.text
    finally:
        settings.multi_user = orig_multi_user
        settings.admin_password = orig_pwd
        db.rebind(orig_db)


def test_bedrock_stepped_ipv6_ports():
    from app.core.server_properties import _bedrock_v6_port_for

    assert _bedrock_v6_port_for(19132) == 19133
    assert _bedrock_v6_port_for(19134) == 19135
    assert _bedrock_v6_port_for(19136) == 19137
    assert _bedrock_v6_port_for(19138) == 19139
    assert _bedrock_v6_port_for(19140) == 19141
    assert _bedrock_v6_port_for(25565) == 26565


def test_bootstrap_handles_none_mc_port(tmp_path: Path):
    import types as _types
    orig_db = db.db_path
    try:
        db.rebind(tmp_path / "none_port.db")
        data_dir = tmp_path / "d"
        backups_dir = tmp_path / "b"
        data_dir.mkdir()
        backups_dir.mkdir()
        fake = _types.SimpleNamespace(
            admin_user="admin",
            admin_password="pw",
            _default_data_dir=data_dir,
            _default_backups_dir=backups_dir,
            data_dir=data_dir,
            backups_dir=backups_dir,
            panel_state_dir=tmp_path,
            _default_runtime_config={},
            get_instance_label=lambda: "DockerFresh",
            get_configured_mc_port=lambda: None,
        )
        db.bootstrap_and_migrate(fake)
        inst = db.get_instance("default")
        assert inst is not None
        assert inst["mc_port"] == 25565
    finally:
        db.rebind(orig_db)


def test_v181_full_upgrade_migration_preserves_running_server_specs(tmp_path: Path):
    import json as _json
    import types as _types

    orig_db = db.db_path
    try:
        db.rebind(tmp_path / "upgrade_v181.db")
        data_dir = tmp_path / "server_data"
        backups_dir = tmp_path / "server_backups"
        state_dir = tmp_path / ".dockraft_state"
        data_dir.mkdir()
        backups_dir.mkdir()
        state_dir.mkdir()

        cfg_payload = {
            "server_name": "Cobbleverse SMP",
            "server_type": "fabric",
            "server_version": "1.21.1",
            "max_ram": "8G",
            "cpu_cores": 4,
            "disk_limit_gb": 40.0,
            "backup_max_count": 10,
        }
        (data_dir / "dockraft_config.json").write_text(_json.dumps(cfg_payload), encoding="utf-8")
        (data_dir / "server.properties").write_text("server-port=25567\nmotd=Cobbleverse\n", encoding="utf-8")
        (data_dir / "tasks.json").write_text(
            _json.dumps([
                {"id": "t1", "name": "Restart", "action": "restart", "created_at": "2026-01-01 00:00:00"},
                {"id": "t1", "name": "Restart Dup", "action": "restart", "created_at": "2026-01-01 00:00:00"},
            ]),
            encoding="utf-8",
        )
        (data_dir / "activity_logs.json").write_text(
            _json.dumps([
                {"timestamp": "2026-01-01 00:00:00", "iso": "2026-01-01T00:00:00", "created_at": None, "category": "server", "action": "Start", "details": "ok", "user": "admin", "status": "success"}
            ]),
            encoding="utf-8",
        )
        (data_dir / "webhooks.json").write_text(_json.dumps({"discord": {"enabled": True, "webhook_url": "https://example.com"}}), encoding="utf-8")
        (data_dir / "dockraft_players.json").write_text(_json.dumps({"Marcus": {"last_connection": "2026-01-01", "last_timestamp": 1700000000.0}}), encoding="utf-8")
        (state_dir / ".revoked_tokens.json").write_text(_json.dumps(["123:n:fp:sig"]), encoding="utf-8")

        fake = _types.SimpleNamespace(
            admin_user="admin",
            admin_password="pw",
            _default_data_dir=data_dir,
            _default_backups_dir=backups_dir,
            data_dir=data_dir,
            backups_dir=backups_dir,
            panel_state_dir=state_dir,
            _default_runtime_config={"max_ram": "2G"},
            get_instance_label=lambda: "Cobbleverse SMP",
            get_configured_mc_port=lambda: None,
        )
        db.bootstrap_and_migrate(fake)
        db.bootstrap_and_migrate(fake)

        inst = db.get_instance("default")
        assert inst["name"] == "Cobbleverse SMP"
        assert inst["mc_port"] == 25567
        assert inst["max_ram_mb"] == 8192
        assert inst["max_cpu_cores"] == 4
        assert inst["max_disk_gb"] == 40.0
        assert inst["max_backups"] == 10
        rt_cfg = db.get_instance_runtime_config("default")
        assert rt_cfg["server_type"] == "fabric"
        assert rt_cfg["max_ram"] == "8G"
        assert len(db.load_tasks("default")) == 1
        assert len(db.load_activity_logs("default")) == 1
        assert db.get_webhooks("default")["discord"]["enabled"] is True
        assert "Marcus" in db.load_players("default")
        assert "123:n:fp:sig" in db.load_revoked_tokens()
        # Non-destructive: legacy files remain intact
        assert (data_dir / "dockraft_config.json").is_file()
    finally:
        db.rebind(orig_db)


def test_scoped_manager_proxy_dict_preserves_attributes_on_monkeypatch_undo():
    from app.core.downloader import downloader
    from app.core.plugin_manager import plugin_manager
    from app.core.process_manager import process_manager

    assert "process" in process_manager.__dict__
    assert "active_download" in downloader.__dict__
    assert "plugins_dir" in plugin_manager.__dict__

    mp = pytest.MonkeyPatch()
    mp.setattr(process_manager, "process", "fake-proc")
    mp.setattr(downloader, "active_download", {"status": "downloading"})
    mp.setattr(plugin_manager, "plugins_dir", Path("fake-plugins"))
    assert process_manager.process == "fake-proc"
    mp.undo()

    assert hasattr(process_manager, "process")
    assert hasattr(downloader, "active_download")
    assert hasattr(plugin_manager, "plugins_dir")
