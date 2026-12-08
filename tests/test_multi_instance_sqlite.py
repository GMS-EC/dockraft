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
        import re as _re
        assert _re.match(r"^srv-[0-9a-f]{10}$", inst_id)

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
            assert ids == [inst_id]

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

            # Client UI shows assigned Connect IP only in sidebar (not banner), keeps title "Dockraft", hides "client" role badge, and locks installer resources
            r_srv = alice_client.get("/?server=inst-a")
            assert r_srv.status_code == 200
            assert "<title>Dockraft</title>" in r_srv.text
            assert 'role-client' not in r_srv.text
            assert 'id="banner-address-bar"' not in r_srv.text
            assert 'id="sidebar-display-address">alice.playit.gg:25570</code>' in r_srv.text
            assert 'id="installer-client-plan-box"' in r_srv.text
            assert 'id="install-cpu-cores" min="1" max="64" value="2" disabled' in r_srv.text
            assert 'id="install-max-ram" value="2G"' in r_srv.text and 'disabled' in r_srv.text

            # Backend installer quota enforcement clamps client requests to admin-assigned plan
            from app.core.instance_context import instance_scope, set_current_user_ctx, reset_current_user_ctx
            from app.routers.installer import _resolve_install_resources
            tok_u = set_current_user_ctx({"id": u1["id"], "username": "alice", "role": "client"})
            try:
                with instance_scope("inst-a"):
                    eff_min, eff_max, eff_cpu, eff_disk = _resolve_install_resources("8G", "16G", 8, 500.0)
                    assert (eff_min, eff_max, eff_cpu, eff_disk) == ("1G", "2G", 2, 5.0)
            finally:
                reset_current_user_ctx(tok_u)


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
            assert client.get("/api/admin/billing").status_code == 403
            assert client.get("/api/admin/billing/payments").status_code == 403
            assert client.get("/api/admin/billing/automation").status_code == 403
            assert client.get("/api/admin/plans").status_code == 403
            assert client.post("/api/admin/plans", json={"name": "Basic"}).status_code == 403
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
    orig_data = settings._default_data_dir
    orig_backups = settings._default_backups_dir
    try:
        db.rebind(tmp_path / "hub_views.db")
        settings._default_data_dir = tmp_path / "data"
        settings._default_backups_dir = tmp_path / "backups"
        settings._default_data_dir.mkdir(parents=True, exist_ok=True)
        (settings._default_data_dir / "server.properties").write_text("server-port=25565\n", encoding="utf-8")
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
            assert 'id="tab-btn-hub-playit"' not in r_hub.text
            assert 'id="tab-btn-hub-users"' not in r_hub.text
            assert 'id="tab-btn-hub-billing"' not in r_hub.text
            assert 'id="tab-btn-hub-plans"' not in r_hub.text
            assert 'id="tab-hub-billing"' not in r_hub.text
            assert 'id="tab-hub-plans"' not in r_hub.text
            assert 'id="admin-billing-auto-details"' not in r_hub.text
            assert 'id="create-srv-plan"' not in r_hub.text
            assert 'id="tab-btn-hub-create-server"' in r_hub.text
            assert 'id="btn-open-account-modal"' in r_hub.text
            assert 'id="btn-back-to-hub"' in r_hub.text
            # 2FA and Passkeys endpoints remain accessible for admin when MULTI_USER=false
            assert client.get("/api/auth/me").status_code == 200
            assert client.get("/api/auth/2fa/status").status_code == 200
            assert client.get("/api/auth/passkeys").status_code == 200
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
            assert 'id="tab-btn-hub-billing"' in r_hub_mu.text
            assert 'id="tab-btn-hub-plans"' in r_hub_mu.text
            assert 'id="tab-hub-billing"' in r_hub_mu.text
            assert 'id="tab-hub-plans"' in r_hub_mu.text
            assert 'id="admin-billing-auto-details"' in r_hub_mu.text
            assert 'id="create-srv-plan"' in r_hub_mu.text
    finally:
        settings.multi_user = orig_multi_user
        settings.admin_password = orig_pwd
        settings._default_data_dir = orig_data
        settings._default_backups_dir = orig_backups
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
        # Fresh empty data_dir must NOT auto-create a default server
        assert db.get_instance("default") is None
        assert db.list_instances() == []

        # Legacy upgrade (existing server.properties without server-port) migrates 'default' on port 25565
        (data_dir / "server.properties").write_text("motd=Legacy\n", encoding="utf-8")
        db.set_meta("legacy_json_migrated", "0")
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


def test_client_profile_billing_migration_and_self_password_change(multi_env, tmp_path: Path):
    import sqlite3 as _sqlite3

    # 1. Verify idempotent ALTER TABLE migration on legacy v2.0.0 users schema
    legacy_db_path = tmp_path / "legacy_v200.db"
    conn = _sqlite3.connect(str(legacy_db_path))
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'client',
            is_active INTEGER NOT NULL DEFAULT 1,
            token_version INTEGER NOT NULL DEFAULT 1,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO users(username, password_hash, role, is_active, token_version, notes, created_at, updated_at)
        VALUES('legacy_client', 'hash', 'client', 1, 1, 'ok', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    orig_db = db.db_path
    try:
        db.rebind(legacy_db_path)
        migrated = db.get_user_by_username("legacy_client")
        assert migrated is not None
        assert migrated["full_name"] == ""
        assert migrated["billing_cycle"] == "none"
        assert migrated["billing_currency"] == "USD"
        assert migrated["billing_status"] == "active"
    finally:
        db.rebind(orig_db)

    # 2. Admin creates & updates client with full profile & billing metadata
    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200

        # Root env admin cannot change password via /api/auth/change-password
        r_adm_me = admin_client.get("/api/auth/me")
        assert r_adm_me.status_code == 200
        assert r_adm_me.json()["can_change_password"] is False
        assert admin_client.post(
            "/api/auth/change-password",
            json={"current_password": "AdminSecretPassword123!", "new_password": "NewAdminPass123!"},
        ).status_code == 400

        r_create = admin_client.post(
            "/api/admin/users",
            json={
                "username": "carlos_mc",
                "password": "CarlosPass123!",
                "role": "client",
                "full_name": "Carlos Mendoza",
                "email": "carlos@example.com",
                "phone": "+593991112233",
                "billing_cycle": "monthly",
                "billing_amount": 9.99,
                "billing_currency": "USD",
                "next_billing_date": "2027-01-07",
                "billing_status": "active",
                "notes": "Plan Cobblemon",
            },
        )
        assert r_create.status_code == 201
        created = r_create.json()["user"]
        assert created["full_name"] == "Carlos Mendoza"
        assert created["email"] == "carlos@example.com"
        assert created["billing_cycle"] == "monthly"
        assert created["billing_amount"] == 9.99
        assert "password_hash" not in created

        # Invalid email rejected with 400
        assert admin_client.put(
            f"/api/admin/users/{created['id']}",
            json={"email": "not-an-email"},
        ).status_code == 400

        # 3. Client logs in on two sessions, views /api/auth/me, and changes own password
        with TestClient(app) as carlos_other_browser:
            assert carlos_other_browser.post("/api/auth/login", json={"username": "carlos_mc", "password": "CarlosPass123!"}).status_code == 200

            with TestClient(app) as carlos_client:
                assert carlos_client.post("/api/auth/login", json={"username": "carlos_mc", "password": "CarlosPass123!"}).status_code == 200

                r_me = carlos_client.get("/api/auth/me")
                assert r_me.status_code == 200
                me = r_me.json()
                assert me["full_name"] == "Carlos Mendoza"
                assert me["email"] == "carlos@example.com"
                assert me["billing_cycle"] == "monthly"
                assert me["billing_amount"] == 9.99
                assert me["can_change_password"] is True
                assert "password_hash" not in me

                # Wrong current password -> 400
                assert carlos_client.post(
                    "/api/auth/change-password",
                    json={"current_password": "WrongPassword", "new_password": "CarlosNewPass456!"},
                ).status_code == 400

                # Valid change -> 200, keeps current session active, invalidates other session
                r_chg = carlos_client.post(
                    "/api/auth/change-password",
                    json={"current_password": "CarlosPass123!", "new_password": "CarlosNewPass456!"},
                )
                assert r_chg.status_code == 200
                assert carlos_client.get("/api/auth/me").status_code == 200
                assert carlos_other_browser.get("/api/auth/me").status_code == 401

        # Old password fails, new password succeeds
        with TestClient(app) as carlos_relogin:
            assert carlos_relogin.post("/api/auth/login", json={"username": "carlos_mc", "password": "CarlosPass123!"}).status_code == 401
            assert carlos_relogin.post("/api/auth/login", json={"username": "carlos_mc", "password": "CarlosNewPass456!"}).status_code == 200

        # 4. Admin updates client's username & billing data, and resets password
        r_adm_upd = admin_client.put(
            f"/api/admin/users/{created['id']}",
            json={
                "username": "carlos_vip",
                "full_name": "Carlos VIP",
                "billing_status": "overdue",
                "billing_amount": 14.5,
            },
        )
        assert r_adm_upd.status_code == 200
        assert r_adm_upd.json()["user"]["username"] == "carlos_vip"
        assert r_adm_upd.json()["user"]["billing_status"] == "overdue"

        # Duplicate username rejected with 409
        assert admin_client.put(f"/api/admin/users/{created['id']}", json={"username": "admin"}).status_code == 409

        # Admin auto-generates temporary password via reset-password endpoint
        r_rst_auto = admin_client.post(f"/api/admin/users/{created['id']}/reset-password", json={})
        assert r_rst_auto.status_code == 200
        temp_pwd = r_rst_auto.json()["temporary_password"]
        assert len(temp_pwd) >= 8

        with TestClient(app) as c_temp:
            assert c_temp.post("/api/auth/login", json={"username": "carlos_vip", "password": "CarlosNewPass456!"}).status_code == 401
            assert c_temp.post("/api/auth/login", json={"username": "carlos_vip", "password": temp_pwd}).status_code == 200

        # Admin sets explicit password via reset-password endpoint
        r_rst_custom = admin_client.post(
            f"/api/admin/users/{created['id']}/reset-password",
            json={"new_password": "AdminSetPass789!"},
        )
        assert r_rst_custom.status_code == 200
        assert r_rst_custom.json()["temporary_password"] == "AdminSetPass789!"

        with TestClient(app) as c_custom:
            assert c_custom.post("/api/auth/login", json={"username": "carlos_vip", "password": "AdminSetPass789!"}).status_code == 200

        # Root env admin cannot be reset via SQLite endpoint
        adm_id = admin_client.get("/api/auth/me").json()["id"]
        assert admin_client.post(f"/api/admin/users/{adm_id}/reset-password", json={}).status_code == 400


def test_plans_crud_and_rbac(multi_env):
    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        r_create = admin_client.post(
            "/api/admin/plans",
            json={
                "name": "Plan Esmeralda 4GB",
                "description": "Survival con mods",
                "max_ram_mb": 4096,
                "max_cpu_cores": 3,
                "max_disk_gb": 20.0,
                "max_backups": 8,
                "billing_type": "recurring",
                "billing_cycle": "monthly",
                "price": 9.99,
                "currency": "USD",
                "is_active": True,
            },
        )
        assert r_create.status_code == 201
        plan = r_create.json()["plan"]
        plan_id = plan["id"]
        assert plan["max_ram_mb"] == 4096
        assert plan["price"] == 9.99

        r_list = admin_client.get("/api/admin/plans")
        assert r_list.status_code == 200
        assert any(p["id"] == plan_id for p in r_list.json()["plans"])

        r_upd = admin_client.put(f"/api/admin/plans/{plan_id}", json={"price": 12.5, "is_active": False})
        assert r_upd.status_code == 200
        assert r_upd.json()["plan"]["price"] == 12.5
        assert r_upd.json()["plan"]["is_active"] == 0

        # Create a client and verify RBAC blocks /api/admin/plans
        r_user = admin_client.post(
            "/api/admin/users",
            json={"username": "planclient", "password": "Password123!", "role": "client"},
        )
        assert r_user.status_code == 201

        with TestClient(app) as c_client:
            assert c_client.post("/api/auth/login", json={"username": "planclient", "password": "Password123!"}).status_code == 200
            assert c_client.get("/api/admin/plans").status_code == 403
            assert c_client.post("/api/admin/plans", json={"name": "Hack"}).status_code == 403

        assert admin_client.delete(f"/api/admin/plans/{plan_id}").status_code == 200


def test_smtp_config_masking_and_test_email(multi_env, monkeypatch):
    from app.core import mailer

    sent_messages = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=15):
            self.host = host
            self.port = port

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            pass

        def starttls(self):
            pass

        def login(self, user, password):
            self.logged_in = (user, password)

        def sendmail(self, from_addr, to_addrs, msg_str):
            sent_messages.append({"from": from_addr, "to": to_addrs, "msg": msg_str})

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        r_save = admin_client.put(
            "/api/admin/smtp",
            json={
                "enabled": True,
                "host": "smtp.example.com",
                "port": 587,
                "username": "bot@example.com",
                "password": "super-secret-app-password",
                "from_addr": "panel@example.com",
                "from_name": "Dockraft Panel",
                "use_tls": True,
                "panel_url": "https://mc.example.com",
            },
        )
        assert r_save.status_code == 200
        assert r_save.json()["smtp"]["password"] == mailer.SECRET_MASK
        assert r_save.json()["smtp"]["has_password"] is True

        # Re-saving with masked password preserves stored password
        r_resave = admin_client.put(
            "/api/admin/smtp",
            json={
                "enabled": True,
                "host": "smtp.example.com",
                "port": 587,
                "username": "bot@example.com",
                "password": mailer.SECRET_MASK,
                "from_addr": "panel@example.com",
                "from_name": "Dockraft Panel",
                "use_tls": True,
            },
        )
        assert r_resave.status_code == 200
        from app.core.database import db
        assert db.get_smtp_config()["password"] == "super-secret-app-password"

        r_test = admin_client.post("/api/admin/smtp/test", json={"to_addr": "dest@example.com"})
        assert r_test.status_code == 200
        assert len(sent_messages) == 1
        assert sent_messages[0]["to"] == ["dest@example.com"]

        # Client RBAC on SMTP
        admin_client.post("/api/admin/users", json={"username": "smtpcli", "password": "Password123!", "role": "client"})
        with TestClient(app) as c_client:
            assert c_client.post("/api/auth/login", json={"username": "smtpcli", "password": "Password123!"}).status_code == 200
            assert c_client.get("/api/admin/smtp").status_code == 403
            assert c_client.post("/api/admin/smtp/test", json={"to_addr": "x@y.com"}).status_code == 403


def test_create_server_with_plan_billing_welcome_email_and_auth_me(multi_env, monkeypatch):
    from app.core import mailer

    sent_messages = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=15):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            pass

        def starttls(self):
            pass

        def login(self, user, password):
            pass

        def sendmail(self, from_addr, to_addrs, msg_str):
            sent_messages.append({"from": from_addr, "to": to_addrs, "msg": msg_str})

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        r_user = admin_client.post(
            "/api/admin/users",
            json={
                "username": "sofia_mc",
                "password": "OldPassword123!",
                "role": "client",
                "full_name": "Sofia Lopez",
                "email": "sofia@example.com",
            },
        )
        assert r_user.status_code == 201
        sofia_id = r_user.json()["user"]["id"]

        r_plan = admin_client.post(
            "/api/admin/plans",
            json={
                "name": "Plan Diamante",
                "max_ram_mb": 6144,
                "max_cpu_cores": 4,
                "max_disk_gb": 30.0,
                "max_backups": 10,
                "billing_type": "recurring",
                "billing_cycle": "monthly",
                "price": 15.0,
                "currency": "USD",
            },
        )
        assert r_plan.status_code == 201
        plan_id = r_plan.json()["plan"]["id"]

        admin_client.put(
            "/api/admin/smtp",
            json={
                "enabled": True,
                "host": "smtp.example.com",
                "port": 587,
                "username": "bot@example.com",
                "password": "app-password",
                "from_addr": "panel@example.com",
                "panel_url": "https://panel.example.com",
            },
        )

        r_srv = admin_client.post(
            "/api/admin/instances",
            json={
                "name": "Sofia Survival",
                "owner_id": sofia_id,
                "mc_port": 25577,
                "display_address": "sofia.joinmc.link",
                "max_ram_mb": 6144,
                "max_cpu_cores": 4,
                "max_disk_gb": 30.0,
                "max_backups": 10,
                "plan_id": plan_id,
                "plan_name": "Plan Diamante",
                "billing_type": "recurring",
                "billing_cycle": "monthly",
                "billing_amount": 15.0,
                "billing_currency": "USD",
                "next_billing_date": "2026-12-31",
                "billing_status": "active",
                "send_welcome_email": True,
                "reset_client_password": True,
                "client_temp_password": "TempSofiaPass99!",
            },
        )
        assert r_srv.status_code == 201
        body = r_srv.json()
        assert body["email_sent"] is True
        assert body["email_error"] is None
        assert body["instance"]["plan_name"] == "Plan Diamante"
        assert len(sent_messages) == 1
        assert sent_messages[0]["to"] == ["sofia@example.com"]
        import email as _email
        parsed_msg = _email.message_from_string(sent_messages[0]["msg"])
        decoded_bodies = "\n".join(
            part.get_payload(decode=True).decode("utf-8")
            for part in parsed_msg.walk()
            if part.get_content_maintype() == "text"
        )
        assert "TempSofiaPass99!" in decoded_bodies
        assert "Sofia Survival" in decoded_bodies

        # Client logs in with temp password and sees servers_billing in /api/auth/me
        with TestClient(app) as c_sofia:
            assert c_sofia.post("/api/auth/login", json={"username": "sofia_mc", "password": "TempSofiaPass99!"}).status_code == 200
            r_me = c_sofia.get("/api/auth/me")
            assert r_me.status_code == 200
            sb = r_me.json()["servers_billing"]
            assert len(sb) == 1
            assert sb[0]["plan_name"] == "Plan Diamante"
            assert sb[0]["billing_amount"] == 15.0
            assert sb[0]["next_billing_date"] == "2026-12-31"

        # SMTP failure must NOT abort server creation
        class BrokenSMTP:
            def __init__(self, *args, **kwargs):
                raise OSError("SMTP connection refused")

        monkeypatch.setattr(mailer.smtplib, "SMTP", BrokenSMTP)
        r_srv2 = admin_client.post(
            "/api/admin/instances",
            json={
                "name": "Sofia Creative",
                "owner_id": sofia_id,
                "mc_port": 25578,
                "send_welcome_email": True,
            },
        )
        assert r_srv2.status_code == 201
        assert r_srv2.json()["email_sent"] is False
        assert "SMTP connection refused" in r_srv2.json()["email_error"]


def test_admin_user_cannot_be_deactivated_or_deleted(multi_env):
    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        r_adm2 = admin_client.post(
            "/api/admin/users",
            json={"username": "admin_sec", "password": "AdminSecPass123!", "role": "admin"},
        )
        assert r_adm2.status_code == 201
        adm2_id = r_adm2.json()["user"]["id"]

        r_deact = admin_client.put(f"/api/admin/users/{adm2_id}", json={"is_active": False})
        assert r_deact.status_code == 400
        r_del = admin_client.delete(f"/api/admin/users/{adm2_id}")
        assert r_del.status_code == 400


def test_hub_five_tabs_collapsible_smtp_and_unique_ids(multi_env):
    import re

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        r = admin_client.get("/?view=hub")
        assert r.status_code == 200
        html = r.text
        for tab_btn_id in (
            "tab-btn-hub-servers",
            "tab-btn-hub-network",
            "tab-btn-hub-notifications",
            "tab-btn-hub-users",
            "tab-btn-hub-billing",
            "tab-btn-hub-plans",
            "tab-btn-hub-create-server",
        ):
            assert tab_btn_id in html

        # Notificaciones tab appears right below Monitor and holds SMTP & Telegram
        assert html.index("tab-btn-hub-network") < html.index("tab-btn-hub-notifications")
        assert html.index("tab-btn-hub-notifications") < html.index("tab-btn-hub-users")
        assert "tab-hub-notifications" in html
        assert "hub-res-chart-canvas" in html

        # Collapsible SMTP <details> must be closed by default (no 'open' attribute)
        m_details = re.search(r'<details[^>]*id="admin-smtp-details"[^>]*>', html)
        assert m_details is not None
        assert " open" not in m_details.group(0).lower()

        # Billing fields removed from Users tab & simplified Create Server fields removed
        assert "admin-user-billing-cycle" not in html
        for removed_id in (
            "create-srv-id",
            "create-srv-send-email",
            "create-srv-next-billing",
            "create-srv-billing-currency",
        ):
            assert removed_id not in html

        # Zero duplicate DOM IDs across rendered Hub HTML
        ids = re.findall(r'id="([^"]+)"', html)
        dups = {i for i in ids if ids.count(i) > 1}
        assert dups == set()


def test_billing_auto_due_date_summary_and_quick_renew(multi_env):
    from datetime import date, timedelta
    from app.routers.admin import _add_billing_cycle

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200

        r_cli = admin_client.post(
            "/api/admin/users",
            json={"username": "billcli", "password": "Password123!", "role": "client", "email": "bill@example.com"},
        )
        assert r_cli.status_code == 201
        cli_id = r_cli.json()["user"]["id"]

        # 1. Create server with empty next_billing_date -> auto-calculated 1 month from today
        r_s1 = admin_client.post(
            "/api/admin/instances",
            json={
                "name": "Survival Pro",
                "owner_id": cli_id,
                "mc_port": 25580,
                "billing_type": "recurring",
                "billing_cycle": "monthly",
                "billing_amount": 5.0,
                "billing_currency": "USD",
                "billing_status": "active",
            },
        )
        assert r_s1.status_code == 201
        s1 = r_s1.json()["instance"]
        expected_due = _add_billing_cycle(date.today(), "monthly").isoformat()
        assert s1["next_billing_date"] == expected_due

        # 2. Creating another server with the same name auto-generates unique slug (201, no 409)
        r_s2 = admin_client.post(
            "/api/admin/instances",
            json={
                "name": "Survival Pro",
                "owner_id": cli_id,
                "mc_port": 25581,
                "billing_type": "recurring",
                "billing_cycle": "monthly",
                "billing_amount": 5.0,
                "billing_currency": "USD",
                "billing_status": "active",
            },
        )
        assert r_s2.status_code == 201
        s2 = r_s2.json()["instance"]
        assert s2["id"] != s1["id"]

        # 3. Simulate s1 overdue & suspended, s2 expiring in 2 days
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        in_two_days = (date.today() + timedelta(days=2)).isoformat()
        assert admin_client.put(
            f"/api/admin/instances/{s1['id']}",
            json={"next_billing_date": yesterday, "billing_status": "overdue", "suspended": True},
        ).status_code == 200
        assert admin_client.put(
            f"/api/admin/instances/{s2['id']}",
            json={"next_billing_date": in_two_days, "billing_status": "active"},
        ).status_code == 200

        r_bill = admin_client.get("/api/admin/billing")
        assert r_bill.status_code == 200
        bill_data = r_bill.json()
        assert bill_data["summary"]["overdue_count"] == 1
        assert bill_data["summary"]["expiring_soon_count"] == 1
        # Ordered: overdue first, expiring_soon second
        urgencies = [it["id"] for it in bill_data["items"][:2]]
        assert urgencies == [s1["id"], s2["id"]]

        # 4. Quick renew overdue server -> unsuspends & advances 1 month from today
        r_ren1 = admin_client.post(f"/api/admin/billing/{s1['id']}/renew", json={})
        assert r_ren1.status_code == 200
        ren1 = r_ren1.json()
        assert ren1["next_billing_date"] == expected_due
        assert ren1["instance"]["billing_status"] == "active"
        assert ren1["instance"]["suspended"] is False

        # 5. Quick renew expiring-soon server -> extends 1 month from existing future due date
        r_ren2 = admin_client.post(f"/api/admin/billing/{s2['id']}/renew", json={})
        assert r_ren2.status_code == 200
        expected_s2_due = _add_billing_cycle(date.fromisoformat(in_two_days), "monthly").isoformat()
        assert r_ren2.json()["next_billing_date"] == expected_s2_due

        # 6. Client RBAC blocked on /api/admin/billing*
        with TestClient(app) as c_cli:
            assert c_cli.post("/api/auth/login", json={"username": "billcli", "password": "Password123!"}).status_code == 200
            assert c_cli.get("/api/admin/billing").status_code == 403
            assert c_cli.post(f"/api/admin/billing/{s1['id']}/renew", json={}).status_code == 403


def test_create_server_inline_new_client_auto_username_and_temp_password(multi_env, monkeypatch):
    import email as _email
    from app.core import mailer

    sent_messages = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=15):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            pass

        def starttls(self):
            pass

        def login(self, user, password):
            pass

        def sendmail(self, from_addr, to_addrs, msg_str):
            sent_messages.append({"from": from_addr, "to": to_addrs, "msg": msg_str})

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200

        admin_client.put(
            "/api/admin/smtp",
            json={
                "enabled": True,
                "host": "smtp.example.com",
                "port": 587,
                "username": "bot@example.com",
                "password": "app-password",
                "from_addr": "panel@example.com",
                "panel_url": "https://panel.example.com",
            },
        )

        # 1. Create server with inline client ("María José Pérez") -> auto username "maria.perez" + temp pwd + email
        r_srv = admin_client.post(
            "/api/admin/instances",
            json={
                "name": "Mundo Maria",
                "mc_port": 25590,
                "new_client_full_name": "María José Pérez",
                "new_client_email": "maria@example.com",
                "new_client_phone": "+593991234567",
                "send_welcome_email": True,
            },
        )
        assert r_srv.status_code == 201
        data = r_srv.json()
        assert data["created_user"] is not None
        assert data["created_user"]["username"] == "maria.perez"
        assert data["created_user"]["full_name"] == "María José Pérez"
        temp_pwd = data["temporary_password"]
        assert temp_pwd and len(temp_pwd) >= 8
        assert data["email_sent"] is True
        assert len(sent_messages) == 1
        assert sent_messages[0]["to"] == ["maria@example.com"]

        parsed_msg = _email.message_from_string(sent_messages[0]["msg"])
        decoded_bodies = "\n".join(
            part.get_payload(decode=True).decode("utf-8")
            for part in parsed_msg.walk()
            if part.get_content_maintype() == "text"
        )
        assert "maria.perez" in decoded_bodies
        assert temp_pwd in decoded_bodies

        # New client can immediately log in with generated username & temp password
        with TestClient(app) as c_maria:
            assert c_maria.post("/api/auth/login", json={"username": "maria.perez", "password": temp_pwd}).status_code == 200
            r_inst = c_maria.get("/api/instances")
            assert r_inst.status_code == 200
            assert any(i["name"] == "Mundo Maria" for i in r_inst.json()["instances"])

        # 2. Same full name creates deduplicated username "maria.perez2"
        r_srv2 = admin_client.post(
            "/api/admin/instances",
            json={
                "name": "Mundo Maria 2",
                "mc_port": 25591,
                "new_client_full_name": "María José Pérez",
                "new_client_email": "maria2@example.com",
                "send_welcome_email": False,
            },
        )
        assert r_srv2.status_code == 201
        assert r_srv2.json()["created_user"]["username"] == "maria.perez2"

        # 3. Conflicting port (409) must NOT create an orphan user
        r_fail = admin_client.post(
            "/api/admin/instances",
            json={
                "name": "Orphan Server",
                "mc_port": 25590,
                "new_client_full_name": "Orphan User",
                "new_client_email": "orphan@example.com",
            },
        )
        assert r_fail.status_code == 409
        assert db.get_user_by_username("orphan.user") is None


def test_admin_telegram_config_test_renewals_expirations_and_crashes(multi_env, monkeypatch):
    from datetime import date, timedelta
    from unittest.mock import AsyncMock, MagicMock
    from app.core import admin_notifications
    from app.core.webhook_manager import webhook_manager

    tg_calls = []

    async def fake_post(self, url, **kwargs):
        tg_calls.append({"url": url, "json": kwargs.get("json", {})})
        resp = MagicMock()
        resp.status_code = 200
        resp.text = '{"ok": true}'
        return resp

    monkeypatch.setattr(admin_notifications.httpx.AsyncClient, "post", fake_post)

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200

        # 1. Save Admin Telegram config & verify token masking
        r_save = admin_client.put(
            "/api/admin/telegram",
            json={
                "enabled": True,
                "bot_token": "999888:SecretBotToken",
                "chat_id": "-100555444",
                "notify_crashes": True,
                "notify_failures": True,
                "notify_renewals": True,
                "notify_expirations": True,
            },
        )
        assert r_save.status_code == 200
        assert r_save.json()["telegram"]["bot_token"] == admin_notifications.SECRET_MASK
        assert r_save.json()["telegram"]["has_token"] is True

        # Re-saving with masked token preserves stored token
        r_resave = admin_client.put(
            "/api/admin/telegram",
            json={
                "enabled": True,
                "bot_token": admin_notifications.SECRET_MASK,
                "chat_id": "-100555444",
            },
        )
        assert r_resave.status_code == 200
        assert db.get_telegram_config()["bot_token"] == "999888:SecretBotToken"

        # 2. Test endpoint sends Telegram message
        r_test = admin_client.post("/api/admin/telegram/test", json={})
        assert r_test.status_code == 200
        assert len(tg_calls) == 1
        assert "999888:SecretBotToken" in tg_calls[0]["url"]

        # 3. Renewal triggers Admin Telegram alert
        r_srv = admin_client.post(
            "/api/admin/instances",
            json={"name": "TG Alert Srv", "mc_port": 25595, "billing_cycle": "monthly"},
        )
        assert r_srv.status_code == 201
        srv_id = r_srv.json()["instance"]["id"]

        r_ren = admin_client.post(f"/api/admin/billing/{srv_id}/renew", json={})
        assert r_ren.status_code == 200
        assert len(tg_calls) == 3
        assert "TG Alert Srv" in tg_calls[2]["json"]["text"]

        # 4. Expiration summary triggers Admin Telegram alert when overdue/expiring
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        admin_client.put(
            f"/api/admin/instances/{srv_id}",
            json={"next_billing_date": yesterday, "billing_status": "overdue"},
        )
        r_exp = admin_client.post("/api/admin/billing/notify-expirations")
        assert r_exp.status_code == 200
        assert r_exp.json()["notified"] >= 1
        assert len(tg_calls) == 4
        assert "VENCIDO" in tg_calls[3]["json"]["text"]

        # 5. Server crash dispatch forwards to Admin Telegram even if server Discord is disabled
        webhook_manager.dispatch("server_crash", "Crash Test", "Server crashed unexpectedly")
        import time
        time.sleep(0.15)
        assert len(tg_calls) >= 5
        assert any("Crash Test" in c["json"].get("text", "") for c in tg_calls)

        # 6. Client RBAC blocked on /api/admin/telegram*
        admin_client.post("/api/admin/users", json={"username": "tgcli", "password": "Password123!", "role": "client"})
        with TestClient(app) as c_cli:
            assert c_cli.post("/api/auth/login", json={"username": "tgcli", "password": "Password123!"}).status_code == 200
            assert c_cli.get("/api/admin/telegram").status_code == 403
            assert c_cli.post("/api/admin/telegram/test", json={}).status_code == 403
            assert c_cli.post("/api/admin/billing/notify-expirations").status_code == 403


def test_server_webhooks_discord_only_and_admin_telegram_ui(multi_env):
    import re

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200

        # Server view renders Discord webhook UI only (no per-server Telegram/Email cards)
        r_srv = admin_client.get("/?server=default")
        assert r_srv.status_code == 200
        srv_html = r_srv.text
        assert "webhook-discord-enable" in srv_html
        assert "webhook-telegram-enable" not in srv_html
        assert "webhook-email-enable" not in srv_html
        assert "modal-section-discord" in srv_html
        assert "modal-section-telegram" not in srv_html
        assert "modal-section-email" not in srv_html

        # Hub view renders Admin Telegram collapsible card closed by default and unique IDs
        r_hub = admin_client.get("/?view=hub")
        assert r_hub.status_code == 200
        hub_html = r_hub.text
        m_tg = re.search(r'<details[^>]*id="admin-telegram-details"[^>]*>', hub_html)
        assert m_tg is not None
        assert " open" not in m_tg.group(0).lower()
        assert "billing-notify-tg-btn" in hub_html

        ids = re.findall(r'id="([^"]+)"', hub_html)
        dups = {i for i in ids if ids.count(i) > 1}
        assert dups == set()


def test_delete_default_instance_persists_and_unique_server_ids(multi_env):
    import re

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200

        r_cli = admin_client.post(
            "/api/admin/users",
            json={"username": "urlcli", "password": "Password123!", "role": "client"},
        )
        assert r_cli.status_code == 201
        cli_id = r_cli.json()["user"]["id"]

        # 1. Two servers without explicit ID get distinct opaque srv-<10hex> IDs
        r1 = admin_client.post(
            "/api/admin/instances",
            json={"name": "Survival Alpha", "owner_id": cli_id, "mc_port": 25596},
        )
        r2 = admin_client.post(
            "/api/admin/instances",
            json={"name": "Survival Alpha", "owner_id": cli_id, "mc_port": 25597},
        )
        assert r1.status_code == 201 and r2.status_code == 201
        id1 = r1.json()["instance"]["id"]
        id2 = r2.json()["instance"]["id"]
        assert re.match(r"^srv-[0-9a-f]{10}$", id1)
        assert re.match(r"^srv-[0-9a-f]{10}$", id2)
        assert id1 != id2

        # Client opening /?server=<opaque_id> gets server view
        with TestClient(app) as c_cli:
            assert c_cli.post("/api/auth/login", json={"username": "urlcli", "password": "Password123!"}).status_code == 200
            r_srv_page = c_cli.get(f"/?server={id1}")
            assert r_srv_page.status_code == 200
            assert '"view_mode": "server"' in r_srv_page.text
            assert id1 in r_srv_page.text

        # 2. Fresh install has no auto-created 'default'; if a legacy 'default' exists, deleting it persists across reload
        assert db.get_instance("default") is None
        admin_u = db.get_user_by_username("admin")
        db.create_instance(
            instance_id="default",
            name="Legacy Default",
            owner_id=admin_u["id"],
            data_dir=str(multi_env / "legacy_def"),
            backups_dir=str(multi_env / "legacy_bk"),
            mc_port=25565,
        )
        r_del_def = admin_client.delete("/api/admin/instances/default")
        assert r_del_def.status_code == 200
        assert db.get_instance("default") is None
        assert db.get_meta("default_instance_deleted") == "1"

        db.bootstrap_and_migrate(settings)
        instance_registry.ensure_all_loaded()
        assert db.get_instance("default") is None

        # 3. Deleting all remaining servers still renders Hub cleanly (200)
        assert admin_client.delete(f"/api/admin/instances/{id1}").status_code == 200
        assert admin_client.delete(f"/api/admin/instances/{id2}").status_code == 200
        r_empty_hub = admin_client.get("/?view=hub")
        assert r_empty_hub.status_code == 200


@pytest.mark.asyncio
async def test_billing_lifecycle_reminders_suspend_warn_and_delete(multi_env, monkeypatch):
    import email as _email
    from datetime import date
    from unittest.mock import MagicMock
    from app.core import admin_notifications, mailer
    from app.core.billing_lifecycle import billing_lifecycle

    sent_emails = []
    tg_calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=15):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            pass

        def starttls(self):
            pass

        def login(self, user, password):
            pass

        def sendmail(self, from_addr, to_addrs, msg_str):
            parsed = _email.message_from_string(msg_str)
            body = "\n".join(
                p.get_payload(decode=True).decode("utf-8")
                for p in parsed.walk()
                if p.get_content_maintype() == "text"
            )
            sent_emails.append({"to": to_addrs, "subject": str(parsed["Subject"]), "body": body})

    async def fake_tg_post(self, url, **kwargs):
        tg_calls.append({"url": url, "text": kwargs.get("json", {}).get("text", "")})
        resp = MagicMock()
        resp.status_code = 200
        resp.text = '{"ok": true}'
        return resp

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(admin_notifications.httpx.AsyncClient, "post", fake_tg_post)

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200

        # Configure SMTP & Admin Telegram
        admin_client.put(
            "/api/admin/smtp",
            json={
                "enabled": True,
                "host": "smtp.example.com",
                "port": 587,
                "username": "bot@example.com",
                "password": "app-password",
                "from_addr": "panel@example.com",
                "panel_url": "https://panel.example.com",
            },
        )
        admin_client.put(
            "/api/admin/telegram",
            json={"enabled": True, "bot_token": "111:AAA", "chat_id": "-1001"},
        )

        # Automation settings API + RBAC
        r_auto = admin_client.get("/api/admin/billing/automation")
        assert r_auto.status_code == 200
        assert r_auto.json()["automation"]["remind_days_before"] == 3
        assert r_auto.json()["automation"]["grace_days_before_delete"] == 7

        r_cli = admin_client.post(
            "/api/admin/users",
            json={
                "username": "lifecli",
                "password": "Password123!",
                "role": "client",
                "full_name": "Cliente Ciclo",
                "email": "ciclo@example.com",
            },
        )
        assert r_cli.status_code == 201
        cli_id = r_cli.json()["user"]["id"]

        # Create client server due on 2027-01-10 and an admin server due on 2027-01-10
        r_srv = admin_client.post(
            "/api/admin/instances",
            json={
                "name": "Ciclo Survival",
                "owner_id": cli_id,
                "mc_port": 25598,
                "plan_name": "Plan Diamante",
                "billing_type": "recurring",
                "billing_cycle": "monthly",
                "billing_amount": 5.0,
                "billing_currency": "USD",
                "next_billing_date": "2027-01-10",
                "billing_status": "active",
            },
        )
        assert r_srv.status_code == 201
        srv_id = r_srv.json()["instance"]["id"]

        # Create a dummy file inside server data_dir to verify client can download while suspended & cleanup on delete
        data_file = Path(db.get_instance(srv_id)["data_dir"]) / "world_save.txt"
        data_file.write_text("important world data", encoding="utf-8")

        # D-3 (2027-01-07): 3-day reminder sent once (idempotent)
        res_d3 = await billing_lifecycle.run_check(today=date(2027, 1, 7))
        assert res_d3["reminded_3d"] == 1
        assert len(sent_emails) == 1 and len(tg_calls) == 2
        assert (await billing_lifecycle.run_check(today=date(2027, 1, 7)))["reminded_3d"] == 0
        assert len(sent_emails) == 1

        # D (2027-01-10): Due-today reminder
        res_d0 = await billing_lifecycle.run_check(today=date(2027, 1, 10))
        assert res_d0["reminded_due"] == 1
        assert len(sent_emails) == 2 and len(tg_calls) == 3

        # D+1 (2027-01-11): Auto-suspend + notice, client can still download files
        res_d1 = await billing_lifecycle.run_check(today=date(2027, 1, 11))
        assert res_d1["suspended"] == 1
        inst_row = db.get_instance(srv_id)
        assert inst_row["suspended"] == 1
        assert inst_row["billing_status"] == "overdue"
        assert len(sent_emails) == 3 and len(tg_calls) == 4

        with TestClient(app) as c_cli:
            assert c_cli.post("/api/auth/login", json={"username": "lifecli", "password": "Password123!"}).status_code == 200
            assert c_cli.get("/api/admin/billing/automation").status_code == 403
            r_dl = c_cli.get(f"/api/files/download?path=world_save.txt", headers={"X-Dockraft-Instance": srv_id})
            assert r_dl.status_code == 200
            assert b"important world data" in r_dl.content

        # D+7 (2027-01-17): 1-day pre-deletion warning (NOT deleted yet!)
        res_d7 = await billing_lifecycle.run_check(today=date(2027, 1, 17))
        assert res_d7["warned_delete"] == 1
        assert res_d7["deleted"] == 0
        assert db.get_instance(srv_id) is not None
        assert "descarga tus datos" in sent_emails[-1]["body"].lower()
        assert len(sent_emails) == 4 and len(tg_calls) == 5

        # D+8 (2027-01-18): Auto-deleted from DB and disk + final notice
        res_d8 = await billing_lifecycle.run_check(today=date(2027, 1, 18))
        assert res_d8["deleted"] == 1
        assert db.get_instance(srv_id) is None
        assert not data_file.exists()
        assert len(sent_emails) == 5 and len(tg_calls) == 6

        # Admin-owned server is never auto-suspended or auto-deleted
        r_adm_srv = admin_client.post(
            "/api/admin/instances",
            json={"name": "Admin Own", "mc_port": 25595},
        )
        assert r_adm_srv.status_code == 201
        adm_srv_id = r_adm_srv.json()["instance"]["id"]
        admin_client.put(
            f"/api/admin/instances/{adm_srv_id}",
            json={"billing_type": "recurring", "next_billing_date": "2020-01-01", "billing_status": "active"},
        )
        res_adm = await billing_lifecycle.run_check(today=date(2027, 1, 20))
        assert res_adm["suspended"] == 0 and res_adm["deleted"] == 0
        assert db.get_instance(adm_srv_id) is not None


@pytest.mark.asyncio
async def test_renewal_email_telegram_suspend_banners_and_discord_1click(multi_env, monkeypatch):
    from datetime import date, timedelta
    from app.core import mailer, admin_notifications
    from app.core.billing_lifecycle import billing_lifecycle

    sent_emails = []
    tg_calls = []

    def fake_send_email(smtp_cfg, to_addr, subject, text_body, html_body=""):
        sent_emails.append({"to": to_addr, "subject": subject, "body": html_body or text_body})

    async def fake_tg(event_type, title, description="", fields=None, severity="info", action_hint="", **kwargs):
        tg_calls.append({
            "event_type": event_type,
            "title": title,
            "description": description,
            "fields": fields or [],
            "severity": severity,
            "action_hint": action_hint,
        })
        return True, "ok"

    monkeypatch.setattr(mailer, "send_email_sync", fake_send_email)
    monkeypatch.setattr(admin_notifications, "notify_admin_telegram", fake_tg)
    monkeypatch.setattr(
        db,
        "get_smtp_config",
        lambda: {"enabled": True, "host": "smtp.test", "port": 587, "from_email": "noreply@test.com", "support_contact": "soporte@test.com"},
    )
    monkeypatch.setattr(db, "get_telegram_config", lambda: {"enabled": True, "bot_token": "tok", "chat_id": "123"})

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        r_u = admin_client.post(
            "/api/admin/users",
            json={
                "username": "cliente_ren",
                "password": "userpass123",
                "role": "client",
                "email": "ren@example.com",
            },
        )
        assert r_u.status_code == 201
        owner_id = r_u.json()["user"]["id"]
        due_soon = (date.today() + timedelta(days=2)).isoformat()
        r_crt = admin_client.post(
            "/api/admin/instances",
            json={
                "name": "Srv Renew",
                "owner_id": owner_id,
                "mc_port": 25597,
                "billing_type": "recurring",
                "billing_cycle": "monthly",
                "billing_amount": 15.0,
                "billing_currency": "USD",
                "billing_status": "active",
                "next_billing_date": due_soon,
            },
        )
        assert r_crt.status_code == 201
        srv_id = r_crt.json()["instance"]["id"]

        # 1. Client expiring banner renders when expiring within 3 days
        with TestClient(app) as c_cli:
            assert c_cli.post("/api/auth/login", json={"username": "cliente_ren", "password": "userpass123"}).status_code == 200
            r_page = c_cli.get(f"/?server={srv_id}")
            assert r_page.status_code == 200
            assert "banner-expiring-alert" in r_page.text
            assert "webhooks-channels-modal" not in r_page.text

        # 2. Renew sends BOTH client renewal email and Admin Telegram (success)
        r_ren = admin_client.post(f"/api/admin/billing/{srv_id}/renew")
        assert r_ren.status_code == 200
        assert r_ren.json()["email_sent"] is True
        assert len(sent_emails) == 1
        assert "renovación" in sent_emails[0]["subject"].lower()
        assert "soporte@test.com" in sent_emails[0]["body"]
        assert any(c["severity"] == "success" and "renov" in c["title"].lower() for c in tg_calls)

        # 3. Manual suspend sends Admin Telegram alert and client banner shows delete_scheduled_date
        r_susp = admin_client.post(f"/api/admin/instances/{srv_id}/suspend", json={"suspended": True})
        assert r_susp.status_code == 200
        assert any("suspendido" in c["title"].lower() for c in tg_calls)
        with TestClient(app) as c_cli:
            assert c_cli.post("/api/auth/login", json={"username": "cliente_ren", "password": "userpass123"}).status_code == 200
            r_page_susp = c_cli.get(f"/?server={srv_id}")
            assert r_page_susp.status_code == 200
            assert "banner-suspended-alert" in r_page_susp.text

        # 4. Edge case: server still active on delete_date (was offline during suspend_day)
        r_crt2 = admin_client.post(
            "/api/admin/instances",
            json={
                "name": "Srv Offline",
                "owner_id": owner_id,
                "mc_port": 25598,
                "billing_type": "recurring",
                "billing_cycle": "monthly",
                "billing_amount": 10.0,
                "billing_status": "active",
                "next_billing_date": "2027-01-10",
            },
        )
        assert r_crt2.status_code == 201
        srv2_id = r_crt2.json()["instance"]["id"]
        res_edge = await billing_lifecycle.run_check(today=date(2027, 1, 18))
        assert res_edge["suspended"] >= 1
        assert res_edge["deleted"] == 0
        srv2 = db.get_instance(srv2_id)
        assert srv2 is not None and srv2["suspended"] == 1


def test_upgrade_from_v200_database_and_legacy_env_is_seamless(multi_env, monkeypatch):
    import json
    import sqlite3
    from app.core.database import hash_password

    legacy_db = multi_env / "v200_upgrade.db"
    data_def = multi_env / "v200_default_data"
    bk_def = multi_env / "v200_default_bk"
    data_sec = multi_env / "v200_sec_data"
    bk_sec = multi_env / "v200_sec_bk"
    for d in (data_def, bk_def, data_sec, bk_sec):
        d.mkdir(parents=True, exist_ok=True)

    # Create exact v2.0.0 SQLite schema (without plan_id/billing_* columns, plans, billing_payments, notification_logs)
    conn = sqlite3.connect(str(legacy_db))
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'client',
            is_active INTEGER NOT NULL DEFAULT 1,
            token_version INTEGER NOT NULL DEFAULT 1,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE instances (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            owner_id INTEGER NOT NULL,
            data_dir TEXT NOT NULL,
            backups_dir TEXT NOT NULL,
            mc_port INTEGER NOT NULL DEFAULT 25565,
            display_address TEXT NOT NULL DEFAULT '',
            web_url TEXT NOT NULL DEFAULT '',
            max_ram_mb INTEGER NOT NULL DEFAULT 2048,
            max_cpu_cores INTEGER NOT NULL DEFAULT 2,
            max_disk_gb REAL NOT NULL DEFAULT 10.0,
            max_backups INTEGER NOT NULL DEFAULT 5,
            suspended INTEGER NOT NULL DEFAULT 0,
            runtime_config_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE kv_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """
    )
    now = "2026-12-06T00:00:00+00:00"
    conn.execute(
        "INSERT INTO users(id, username, password_hash, role, is_active, token_version, notes, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (1, "admin", hash_password("AdminSecretPassword123!"), "admin", 1, 1, "", now, now),
    )
    conn.execute(
        "INSERT INTO users(id, username, password_hash, role, is_active, token_version, notes, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (2, "legacycli", hash_password("ClientPass123!"), "client", 1, 1, "v2.0.0 user", now, now),
    )
    conn.execute(
        "INSERT INTO instances(id, name, owner_id, data_dir, backups_dir, mc_port, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
        ("default", "Principal", 1, str(data_def), str(bk_def), 25565, now, now),
    )
    conn.execute(
        "INSERT INTO instances(id, name, owner_id, data_dir, backups_dir, mc_port, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
        ("legacy-srv", "Legacy Survival", 2, str(data_sec), str(bk_sec), 25577, now, now),
    )
    # Plaintext secrets as stored in v2.0.0/v2.0.1
    conn.execute(
        "INSERT INTO kv_meta(key, value) VALUES (?, ?)",
        ("smtp_config", json.dumps({"enabled": True, "host": "smtp.legacy.test", "port": 587, "password": "plain-smtp-password", "from_addr": "noreply@legacy.test"})),
    )
    conn.execute(
        "INSERT INTO kv_meta(key, value) VALUES (?, ?)",
        ("admin_telegram_config", json.dumps({"enabled": True, "bot_token": "12345:PlainToken", "chat_id": "-100999"})),
    )
    conn.commit()
    conn.close()

    # Legacy Playit env vars must be ignored cleanly
    monkeypatch.setenv("PLAYIT_ENABLED", "true")
    monkeypatch.setenv("PLAYIT_SECRET_KEY", "legacy-playit-secret")

    db.rebind(legacy_db)
    db.bootstrap_and_migrate(settings)

    # Verify existing data preserved and new schema present
    assert db.get_instance("default") is not None
    sec_inst = db.get_instance("legacy-srv")
    assert sec_inst is not None and sec_inst["name"] == "Legacy Survival"
    assert db.get_user_by_username("legacycli") is not None

    # Plaintext secrets remain readable
    assert db.get_smtp_config()["password"] == "plain-smtp-password"
    assert db.get_telegram_config()["bot_token"] == "12345:PlainToken"

    # Re-saving encrypts secrets at rest with enc1$ prefix
    db.save_smtp_config({"password": "plain-smtp-password"})
    db.save_telegram_config({"bot_token": "12345:PlainToken"})
    raw_smtp = json.loads(db.get_meta("smtp_config") or "{}")
    raw_tg = json.loads(db.get_meta("admin_telegram_config") or "{}")
    assert str(raw_smtp["password"]).startswith("enc1$")
    assert str(raw_tg["bot_token"]).startswith("enc1$")
    assert db.get_smtp_config()["password"] == "plain-smtp-password"
    assert db.get_telegram_config()["bot_token"] == "12345:PlainToken"

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        assert client.get("/api/admin/billing").status_code == 200
        assert client.get("/api/admin/billing/payments").status_code == 200
        assert client.get("/api/admin/notifications/logs").status_code == 200


def test_v210_folder_zip_db_backup_payments_notif_logs_and_reset_email(multi_env, monkeypatch):
    import io
    import zipfile
    from app.core import mailer

    sent_emails = []

    def fake_send_email(smtp_cfg, to_addr, subject, text_body, html_body=""):
        sent_emails.append({"to": to_addr, "subject": subject, "body": html_body or text_body})
        db.record_notification_log("email", to_addr, subject, "ok", "SMTP OK")

    monkeypatch.setattr(mailer, "send_email_sync", fake_send_email)

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        db.save_smtp_config({"enabled": True, "host": "smtp.test", "port": 587, "from_addr": "noreply@test.com"})

        r_u = admin_client.post(
            "/api/admin/users",
            json={"username": "zipcli", "password": "ClientPass123!", "role": "client", "email": "zipcli@example.com"},
        )
        assert r_u.status_code == 201
        uid = r_u.json()["user"]["id"]

        r_srv = admin_client.post(
            "/api/admin/instances",
            json={"name": "Zip Test Srv", "owner_id": uid, "mc_port": 25596, "billing_amount": 12.5, "billing_currency": "USD"},
        )
        assert r_srv.status_code == 201
        srv_id = r_srv.json()["instance"]["id"]

        # Create a world folder with file inside
        world_dir = Path(db.get_instance(srv_id)["data_dir"]) / "world"
        world_dir.mkdir(parents=True, exist_ok=True)
        (world_dir / "level.dat").write_bytes(b"MC-WORLD-DATA")

        # Suspend server and verify client can still download world folder as .zip while POST is blocked
        assert admin_client.post(f"/api/admin/instances/{srv_id}/suspend", json={"suspended": True}).status_code == 200
        with TestClient(app) as c_cli:
            assert c_cli.post("/api/auth/login", json={"username": "zipcli", "password": "ClientPass123!"}).status_code == 200
            assert c_cli.post("/api/backups/create", headers={"X-Dockraft-Instance": srv_id}).status_code == 403
            r_zip = c_cli.get("/api/files/download?path=world", headers={"X-Dockraft-Instance": srv_id})
            assert r_zip.status_code == 200
            assert "application/zip" in r_zip.headers.get("content-type", "")
            with zipfile.ZipFile(io.BytesIO(r_zip.content), "r") as zf:
                assert "level.dat" in zf.namelist()
                assert zf.read("level.dat") == b"MC-WORLD-DATA"
            # Client cannot download admin DB backup
            assert c_cli.get("/api/admin/db/backup").status_code == 403

        # Admin DB backup returns valid SQLite file
        r_bk = admin_client.get("/api/admin/db/backup")
        assert r_bk.status_code == 200
        assert r_bk.content.startswith(b"SQLite format 3\x00")

        # Renew records billing payment and logs email notification
        r_ren = admin_client.post(f"/api/admin/billing/{srv_id}/renew")
        assert r_ren.status_code == 200
        payments = admin_client.get("/api/admin/billing/payments").json()["payments"]
        assert any(p["instance_id"] == srv_id and p["amount"] == 12.5 for p in payments)
        logs = admin_client.get("/api/admin/notifications/logs").json()["logs"]
        assert any(l["channel"] == "email" and l["recipient"] == "zipcli@example.com" for l in logs)

        # Reset password with send_email=True & resend welcome email
        r_rst = admin_client.post(f"/api/admin/users/{uid}/reset-password", json={"send_email": True})
        assert r_rst.status_code == 200
        assert r_rst.json()["email_sent"] is True
        r_wel = admin_client.post(f"/api/admin/instances/{srv_id}/resend-welcome", json={})
        assert r_wel.status_code == 200
        assert len(sent_emails) >= 3

        # Verify docker-compose.yml pins INSTANCES_DIR=/server_instances inside container
        compose_txt = (Path(__file__).resolve().parent.parent / "docker-compose.yml").read_text(encoding="utf-8")
        assert "- INSTANCES_DIR=/server_instances" in compose_txt


def test_smtp_email_templates_jinja_preview_and_rbac(multi_env):
    from app.core import mailer

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        db.save_smtp_config({"support_contact": "<script>alert(1)</script>Soporte"})

        for tpl_key in mailer.PREVIEW_TEMPLATES:
            r = admin_client.get(f"/api/admin/smtp/preview?template={tpl_key}")
            assert r.status_code == 200
            data = r.json()
            assert data["template"] == tpl_key
            assert data["subject"]
            assert "<table" in data["html"]
            assert "data:image/png;base64," in data["html"]
            assert "#141619" in data["html"]
            assert "#1b1e23" in data["html"]
            assert "#0f172a" not in data["html"]
            assert "DOCKRAFT · MINECRAFT PANEL" not in data["html"]
            assert "<script>alert(1)</script>" not in data["html"]
            assert "&lt;script&gt;alert(1)&lt;/script&gt;" in data["html"]

        assert admin_client.get("/api/admin/smtp/preview?template=invalid_tpl").status_code == 400

        # Client RBAC blocked on preview endpoint
        assert admin_client.post(
            "/api/admin/users",
            json={"username": "prevcli", "password": "ClientPass123!", "role": "client"},
        ).status_code == 201
        with TestClient(app) as c_cli:
            assert c_cli.post("/api/auth/login", json={"username": "prevcli", "password": "ClientPass123!"}).status_code == 200
            assert c_cli.get("/api/admin/smtp/preview?template=welcome").status_code == 403


def test_port_pool_spec_and_admin_availability(multi_env, monkeypatch):
    """Verify MC_JAVA_PORTS / MC_BEDROCK_PORTS parsing, editions (java/bedrock/geyser), dual-port auto-assignment, and plan inheritance."""
    from app.config import parse_port_spec, settings
    from app.main import app

    assert parse_port_spec("25565-25567,25580", step=1) == [25565, 25566, 25567, 25580]
    assert parse_port_spec("19132-19137/udp", step=2) == [19132, 19134, 19136]

    monkeypatch.setattr(settings, "mc_java_ports_spec", "25570-25572")
    monkeypatch.setattr(settings, "mc_bedrock_ports_spec", "19132-19137")

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200

        # 1. Java server auto-picks free TCP port from MC_JAVA_PORTS
        c_java = admin_client.post("/api/admin/instances", json={"name": "JavaPoolOne", "server_edition": "java", "max_ram_mb": 1024})
        assert c_java.status_code == 201
        java_inst = c_java.json()["instance"]
        assert java_inst["server_edition"] == "java"
        assert java_inst["mc_port"] == 25570
        assert java_inst["bedrock_port"] is None

        # 2. Bedrock server auto-picks free UDP port from MC_BEDROCK_PORTS
        c_br = admin_client.post("/api/admin/instances", json={"name": "BedrockPoolOne", "server_edition": "bedrock", "max_ram_mb": 1024})
        assert c_br.status_code == 201
        br_inst = c_br.json()["instance"]
        assert br_inst["server_edition"] == "bedrock"
        assert br_inst["mc_port"] == 19132
        assert br_inst["bedrock_port"] is None

        # 3. Geyser plan -> server inherits edition='geyser' and auto-picks BOTH free TCP (25571) and free UDP (19134)
        p_res = admin_client.post(
            "/api/admin/plans",
            json={"name": "Plan Geyser", "server_edition": "geyser", "max_ram_mb": 2048, "max_cpu_cores": 2, "max_disk_gb": 10.0},
        )
        assert p_res.status_code == 201
        plan_id = p_res.json()["plan"]["id"]
        assert p_res.json()["plan"]["server_edition"] == "geyser"

        c_gey = admin_client.post(
            "/api/admin/instances",
            json={
                "name": "GeyserCrossplay",
                "plan_id": plan_id,
                "max_ram_mb": 1024,
                "display_address": "java.gl.joinmc.link:25571",
                "bedrock_display_address": "bedrock.gl.at.ply.gg:19134",
            },
        )
        assert c_gey.status_code == 201
        gey_inst = c_gey.json()["instance"]
        assert gey_inst["server_edition"] == "geyser"
        assert gey_inst["mc_port"] == 25571
        assert gey_inst["bedrock_port"] == 19134
        assert gey_inst["display_address"] == "java.gl.joinmc.link:25571"
        assert gey_inst["bedrock_display_address"] == "bedrock.gl.at.ply.gg:19134"

        # 4. Another Bedrock server cannot steal Geyser's UDP port (19134 -> 409)
        c_conflict = admin_client.post(
            "/api/admin/instances",
            json={"name": "BedrockConflict", "server_edition": "bedrock", "mc_port": 19134, "max_ram_mb": 1024},
        )
        assert c_conflict.status_code == 409

        # 5. Verify port_pool reflects all occupied TCP + UDP ports (including Geyser's dual allocation)
        inst_res = admin_client.get("/api/admin/instances")
        assert inst_res.status_code == 200
        pool = inst_res.json()["port_pool"]
        java_map = {e["port"]: e for e in pool["java"]}
        assert java_map[25570]["in_use"] is True
        assert java_map[25571]["in_use"] is True
        assert java_map[25571]["used_by_name"] == "GeyserCrossplay"
        assert java_map[25572]["in_use"] is False

        bedrock_map = {e["port"]: e for e in pool["bedrock"]}
        assert bedrock_map[19132]["in_use"] is True
        assert bedrock_map[19134]["in_use"] is True
        assert bedrock_map[19134]["used_by_name"] == "GeyserCrossplay"
        assert bedrock_map[19136]["in_use"] is False

        # 6. Switching Geyser instance back to Java releases its bedrock_port and clears bedrock_display_address
        upd = admin_client.put(f"/api/admin/instances/{gey_inst['id']}", json={"server_edition": "java"})
        assert upd.status_code == 200
        assert upd.json()["instance"]["bedrock_port"] is None
        assert upd.json()["instance"]["bedrock_display_address"] == ""
        pool_after = admin_client.get("/api/admin/instances").json()["port_pool"]
        assert {e["port"]: e for e in pool_after["bedrock"]}[19134]["in_use"] is False

        ov_res = admin_client.get("/api/admin/overview")
        assert ov_res.status_code == 200
        assert "port_pool" in ov_res.json()




