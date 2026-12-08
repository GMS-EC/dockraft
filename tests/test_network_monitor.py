import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import db
from app.core.instance_registry import instance_registry
from app.core.network_monitor import NetworkMonitor
from app.main import app


def _nic(bytes_recv: int, bytes_sent: int, packets_recv: int = 10, packets_sent: int = 10, dropin: int = 0, dropout: int = 0, errin: int = 0, errout: int = 0):
    return SimpleNamespace(
        bytes_recv=bytes_recv,
        bytes_sent=bytes_sent,
        packets_recv=packets_recv,
        packets_sent=packets_sent,
        dropin=dropin,
        dropout=dropout,
        errin=errin,
        errout=errout,
    )


def test_network_monitor_excludes_loopback_and_computes_accurate_rates():
    nm = NetworkMonitor()

    seq = [
        # t = 100.0 (baseline)
        {
            "lo": _nic(999_999_999, 999_999_999),
            "Loopback Pseudo-Interface 1": _nic(500_000_000, 500_000_000),
            "eth0": _nic(1_000_000, 2_000_000, packets_recv=100, packets_sent=200, dropin=1, dropout=2),
        },
        # t = 102.0 (+2s): eth0 +204800 B rx (100.0 KB/s), +409600 B tx (200.0 KB/s)
        {
            "lo": _nic(1_999_999_999, 1_999_999_999),
            "Loopback Pseudo-Interface 1": _nic(900_000_000, 900_000_000),
            "eth0": _nic(1_204_800, 2_409_600, packets_recv=120, packets_sent=240, dropin=3, dropout=2),
        },
        # t = 102.2 (+0.2s): rapid read must preserve cached rate instead of resetting to 0
        {
            "lo": _nic(1_999_999_999, 1_999_999_999),
            "eth0": _nic(1_204_800, 2_409_600, packets_recv=120, packets_sent=240, dropin=3, dropout=2),
        },
    ]
    mono_times = iter([100.0, 102.0, 102.2])

    with patch("app.core.network_monitor.psutil.net_io_counters", side_effect=lambda pernic=True: seq.pop(0) if pernic else None), \
         patch("app.core.network_monitor.time.monotonic", side_effect=lambda: next(mono_times)):
        s0 = nm.sample_once()
        assert s0["interfaces"] == ["eth0"]
        assert s0["rx_kbps"] == 0.0
        assert s0["tx_kbps"] == 0.0

        s1 = nm.sample_once()
        assert s1["rx_kbps"] == 100.0
        assert s1["tx_kbps"] == 200.0
        assert s1["rx_mbps"] == round((102400 * 8) / 1_000_000, 2)
        assert s1["tx_mbps"] == round((204800 * 8) / 1_000_000, 2)
        assert s1["peak_rx_kbps"] == 100.0
        assert s1["peak_tx_kbps"] == 200.0
        assert s1["avg_rx_kbps"] == 100.0
        assert s1["avg_tx_kbps"] == 200.0
        assert s1["dropin"] == 2
        assert s1["dropout"] == 0
        assert s1["session_rx_mb"] == round(204800 / (1024 * 1024), 2)
        assert s1["session_tx_mb"] == round(409600 / (1024 * 1024), 2)

        # Rapid consecutive read (< 0.9s) returns cached rates untouched
        s2 = nm.get_snapshot(mc_port=None)
        assert s2["rx_kbps"] == 100.0
        assert s2["tx_kbps"] == 200.0


@pytest.mark.asyncio
async def test_network_monitor_ping_cache():
    nm = NetworkMonitor()
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res_ok = await nm.ping_address(f"mc://127.0.0.1:{port}", timeout=2.0, force=True)
        assert res_ok["reachable"] is True
        assert res_ok["latency_ms"] is not None and res_ok["latency_ms"] >= 0
        cached = nm.get_cached_ping(f"mc://127.0.0.1:{port}")
        assert cached is not None and cached["reachable"] is True
    finally:
        server.close()
        await server.wait_closed()

    res_fail = await nm.ping_address(f"127.0.0.1:{port}", timeout=0.4, force=True)
    assert res_fail["reachable"] is False
    assert res_fail["latency_ms"] is None


def test_unified_admin_network_monitor_rbac_and_ui_isolation(tmp_path: Path):
    orig_db = db.db_path
    orig_multi_user = settings.multi_user
    orig_pwd = settings.admin_password
    orig_user = settings.admin_user
    orig_state = settings.panel_state_dir
    orig_data = settings._default_data_dir
    orig_backups = settings._default_backups_dir
    try:
        db.rebind(tmp_path / "net_api.db")
        settings.panel_state_dir = tmp_path
        settings._default_data_dir = tmp_path / "data"
        settings._default_backups_dir = tmp_path / "backups"
        settings._default_data_dir.mkdir(parents=True, exist_ok=True)
        (settings._default_data_dir / "server.properties").write_text("server-port=25565\n", encoding="utf-8")
        settings.multi_user = True
        settings.admin_user = "admin"
        settings.admin_password = "AdminPassword123!"
        db.bootstrap_and_migrate(settings)
        admin_u = db.get_user_by_username("admin")
        db.create_instance(
            instance_id="default",
            name="Default Test",
            owner_id=admin_u["id"],
            data_dir=str(settings._default_data_dir),
            backups_dir=str(settings._default_backups_dir),
            mc_port=25565,
            display_address="play.example.com:25565",
        )
        instance_registry.ensure_all_loaded()

        # Direct unit check of unified history payload
        nm = NetworkMonitor()
        sample = nm.record_history_sample()
        assert "servers" in sample and "default" in sample["servers"]
        payload = nm.get_admin_history_payload()
        assert len(payload["history"]) == 1
        assert payload["summary"]["total_servers"] >= 1
        assert "host_cpu_pct" in payload["summary"]
        assert "host_ram_pct" in payload["summary"]
        assert "total_players" in payload["summary"]
        assert "host_cpu_pct" in payload["history"][-1]
        assert any(s["id"] == "default" and "cpu_pct" in s and "ram_mb" in s and "owner_username" in s for s in payload["servers"])

        with TestClient(app) as admin_client:
            assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminPassword123!"}).status_code == 200

            # Old per-server /api/network/* routes are removed
            assert admin_client.get("/api/network/status").status_code == 404
            assert admin_client.get("/api/admin/playit").status_code == 404

            # Admin overview and unified admin network endpoints succeed
            r_ov = admin_client.get("/api/admin/overview")
            assert r_ov.status_code == 200
            ov = r_ov.json()
            assert "network" in ov and "rx_kbps" in ov["network"] and "tx_kbps" in ov["network"]

            r_hist = admin_client.get("/api/admin/network/history")
            assert r_hist.status_code == 200
            body = r_hist.json()
            assert "history" in body and "summary" in body and "servers" in body
            assert any(s["id"] == "default" for s in body["servers"])

            r_ping = admin_client.post("/api/admin/network/ping/default")
            assert r_ping.status_code == 200
            assert r_ping.json()["instance_id"] == "default"

            r_rst = admin_client.post("/api/admin/network/reset")
            assert r_rst.status_code == 200

            # Admin Hub HTML contains Monitor de Red; Server Metrics tab does NOT contain network widgets
            r_hub_admin = admin_client.get("/")
            assert r_hub_admin.status_code == 200
            assert 'id="tab-btn-hub-network"' in r_hub_admin.text
            assert 'id="tab-hub-network"' in r_hub_admin.text
            assert 'id="hub-net-chart-canvas"' in r_hub_admin.text

            r_srv_admin = admin_client.get("/?server=default")
            assert r_srv_admin.status_code == 200
            assert 'id="metric-kpi-net-val"' not in r_srv_admin.text
            assert 'id="metrics-net-chart-canvas"' not in r_srv_admin.text

            # Client user is blocked from all /api/admin/network/* endpoints and Hub network tab
            u_res = admin_client.post("/api/admin/users", json={"username": "netclient", "password": "ClientPass123!", "role": "client"})
            c_id = u_res.json()["user"]["id"]
            admin_client.post("/api/admin/instances", json={"name": "Client Server", "owner_id": c_id, "mc_port": 25575})

            with TestClient(app) as client_c:
                assert client_c.post("/api/auth/login", json={"username": "netclient", "password": "ClientPass123!"}).status_code == 200
                assert client_c.get("/api/admin/network/history").status_code == 403
                assert client_c.post("/api/admin/network/ping/default").status_code == 403
                assert client_c.post("/api/admin/network/reset").status_code == 403

                r_hub_client = client_c.get("/")
                assert r_hub_client.status_code == 200
                assert 'id="tab-btn-hub-network"' not in r_hub_client.text
                assert 'id="tab-hub-network"' not in r_hub_client.text
    finally:
        settings.multi_user = orig_multi_user
        settings.admin_password = orig_pwd
        settings.admin_user = orig_user
        settings.panel_state_dir = orig_state
        settings._default_data_dir = orig_data
        settings._default_backups_dir = orig_backups
        db.rebind(orig_db)


def test_panel_resource_budget_caps_overview_monitor_and_allocation(tmp_path: Path):
    from app.core.network_monitor import network_monitor
    orig_db = db.db_path
    orig_pwd = settings.admin_password
    orig_multi = settings.multi_user
    orig_inst = settings.instances_dir
    orig_data = settings._default_data_dir
    orig_backups = settings._default_backups_dir
    orig_ram = settings.panel_max_ram_gb
    orig_cpu = settings.panel_max_cpu_cores
    orig_disk = settings.panel_max_disk_gb
    try:
        db.rebind(tmp_path / "budget.db")
        settings.instances_dir = tmp_path / "instances"
        settings._default_data_dir = tmp_path / "data"
        settings._default_backups_dir = tmp_path / "backups"
        settings.multi_user = False
        settings.admin_password = "BudgetPassword123!"
        settings.panel_max_ram_gb = 4.0
        settings.panel_max_cpu_cores = 2
        settings.panel_max_disk_gb = 20.0
        db.bootstrap_and_migrate(settings)
        network_monitor.reset_history()

        with TestClient(app) as client:
            assert client.post("/api/auth/login", json={"username": "admin", "password": "BudgetPassword123!"}).status_code == 200

            ov = client.get("/api/admin/overview").json()
            assert ov["panel_budget_active"] is True
            assert ov["host_ram_total_mb"] <= 4096.0
            assert ov["host_cpu_cores"] <= 2
            assert ov["host_disk_total_gb"] <= 20.0

            hist = client.get("/api/admin/network/history").json()
            assert hist["summary"]["panel_budget_active"] is True
            assert hist["summary"]["host_ram_total_mb"] <= 4096.0
            assert hist["summary"]["host_cpu_cores"] <= 2

            # Within budget: 2048 MB RAM, 2 vCPU, 10 GB Disk -> OK
            r1 = client.post(
                "/api/admin/instances",
                json={"name": "Srv 1", "mc_port": 25565, "max_ram_mb": 2048, "max_cpu_cores": 2, "max_disk_gb": 10.0},
            )
            assert r1.status_code == 201

            # Exceeding RAM budget (2048 + 3072 > 4096) -> 400
            r_ram_fail = client.post(
                "/api/admin/instances",
                json={"name": "Srv RAM", "mc_port": 25566, "max_ram_mb": 3072, "max_cpu_cores": 1, "max_disk_gb": 5.0},
            )
            assert r_ram_fail.status_code == 400

            # Exceeding CPU cores budget (3 > 2) -> 400
            r_cpu_fail = client.post(
                "/api/admin/instances",
                json={"name": "Srv CPU", "mc_port": 25567, "max_ram_mb": 1024, "max_cpu_cores": 3, "max_disk_gb": 5.0},
            )
            assert r_cpu_fail.status_code == 400

            # Exceeding Disk budget (10 + 15 > 20) -> 400
            r_disk_fail = client.post(
                "/api/admin/instances",
                json={"name": "Srv Disk", "mc_port": 25568, "max_ram_mb": 1024, "max_cpu_cores": 1, "max_disk_gb": 15.0},
            )
            assert r_disk_fail.status_code == 400
    finally:
        settings.panel_max_ram_gb = orig_ram
        settings.panel_max_cpu_cores = orig_cpu
        settings.panel_max_disk_gb = orig_disk
        settings.instances_dir = orig_inst
        settings._default_data_dir = orig_data
        settings._default_backups_dir = orig_backups
        settings.multi_user = orig_multi
        settings.admin_password = orig_pwd
        db.rebind(orig_db)
