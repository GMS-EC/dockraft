import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import db
from app.core.instance_registry import instance_registry
from app.core.playit_manager import PlayitManager, playit_manager
from app.main import app


def test_playit_parse_output_and_secret_redaction(tmp_path: Path):
    orig_db = db.db_path
    orig_state = settings.panel_state_dir
    orig_key = settings.playit_secret_key
    try:
        db.rebind(tmp_path / "playit_parse.db")
        settings.panel_state_dir = tmp_path
        settings.playit_secret_key = "super-secret-playit-key-123"
        db.bootstrap_and_migrate(settings)
        db.update_instance("default", mc_port=25565, display_address="")

        pm = PlayitManager()
        pm.parse_output_line("Using secret super-secret-playit-key-123")
        assert all("super-secret-playit-key-123" not in line for line in pm.logs)
        assert any("***REDACTED***" in line for line in pm.logs)

        pm.parse_output_line("Visit https://playit.gg/claim/abcd1234EFGH to claim agent")
        assert pm.status == "claiming"
        assert pm.claim_url == "https://playit.gg/claim/abcd1234EFGH"

        pm.parse_output_line("tunnel running: cobble-friends.gl.joinmc.link:25565 => 127.0.0.1:25565")
        assert pm.status == "connected"
        assert pm.claim_url is None
        assert len(pm.tunnels) == 1
        assert pm.tunnels[0]["public_address"] == "cobble-friends.gl.joinmc.link:25565"
        assert pm.tunnels[0]["local_port"] == 25565

        # Auto-synced into default instance when display_address was empty
        default_inst = db.get_instance("default")
        assert default_inst["display_address"] == "cobble-friends.gl.joinmc.link:25565"

        # Existing custom display_address is preserved unless overwrite=True
        db.update_instance("default", display_address="custom.example.com:25565")
        pm.sync_tunnels_to_instances(overwrite=False)
        assert db.get_instance("default")["display_address"] == "custom.example.com:25565"
        pm.sync_tunnels_to_instances(overwrite=True)
        assert db.get_instance("default")["display_address"] == "cobble-friends.gl.joinmc.link:25565"
    finally:
        settings.panel_state_dir = orig_state
        settings.playit_secret_key = orig_key
        db.rebind(orig_db)


@pytest.mark.asyncio
async def test_playit_ping_and_network_stats():
    pm = PlayitManager()
    net1 = pm.sample_network_stats(mc_port=25565)
    net2 = pm.sample_network_stats(mc_port=25565)
    for k in ("rx_kbps", "tx_kbps", "rx_total_mb", "tx_total_mb", "active_connections"):
        assert k in net2
        assert net2[k] >= 0

    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res_ok = await pm.ping_address(f"127.0.0.1:{port}", timeout=2.0, force=True)
        assert res_ok["reachable"] is True
        assert res_ok["latency_ms"] is not None and res_ok["latency_ms"] >= 0
    finally:
        server.close()
        await server.wait_closed()

    res_fail = await pm.ping_address(f"127.0.0.1:{port}", timeout=0.4, force=True)
    assert res_fail["reachable"] is False
    assert res_fail["latency_ms"] is None


def test_playit_api_rbac_and_secret_safety(tmp_path: Path):
    orig_db = db.db_path
    orig_multi_user = settings.multi_user
    orig_pwd = settings.admin_password
    orig_user = settings.admin_user
    orig_state = settings.panel_state_dir
    try:
        db.rebind(tmp_path / "playit_api.db")
        settings.panel_state_dir = tmp_path
        settings.multi_user = True
        settings.admin_user = "admin"
        settings.admin_password = "AdminPassword123!"
        db.bootstrap_and_migrate(settings)
        instance_registry.ensure_all_loaded()

        with patch.object(playit_manager, "restart", new=AsyncMock(return_value={"status": "started"})), \
             patch.object(playit_manager, "stop", new=AsyncMock(return_value=None)):
            with TestClient(app) as admin_client:
                assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminPassword123!"}).status_code == 200

                r_cfg = admin_client.post("/api/admin/playit/config", json={"enabled": True, "secret_key": "my-secret-xyz"})
                assert r_cfg.status_code == 200
                body = r_cfg.json()
                assert body["playit"]["enabled"] is True
                assert body["playit"]["has_secret_key"] is True
                assert "my-secret-xyz" not in str(body)

                r_adm = admin_client.get("/api/admin/playit")
                assert r_adm.status_code == 200
                assert "my-secret-xyz" not in r_adm.text

                # Create client user + owned instance and verify RBAC on /api/admin/playit*
                u_res = admin_client.post("/api/admin/users", json={"username": "client1", "password": "ClientPass123!", "role": "client"})
                c_id = u_res.json()["user"]["id"]
                admin_client.post("/api/admin/instances", json={"name": "Client Server", "owner_id": c_id, "mc_port": 25575})
                with TestClient(app) as client_c:
                    assert client_c.post("/api/auth/login", json={"username": "client1", "password": "ClientPass123!"}).status_code == 200
                    assert client_c.get("/api/admin/playit").status_code == 403
                    assert client_c.post("/api/admin/playit/config", json={"enabled": False}).status_code == 403
                    r_pub = client_c.get("/api/playit/status")
                    assert r_pub.status_code == 200
                    assert "my-secret-xyz" not in r_pub.text
    finally:
        settings.multi_user = orig_multi_user
        settings.admin_password = orig_pwd
        settings.admin_user = orig_user
        settings.panel_state_dir = orig_state
        db.rebind(orig_db)
