from unittest.mock import AsyncMock, MagicMock

import psutil
import pytest

from app.config import settings
from app.core.process_manager import ProcessManager, _select_cpu_affinity_cores
from tests.test_multi_instance_sqlite import multi_env  # noqa: F401


def test_select_cpu_affinity_cores_distribution_and_bounds():
    assert _select_cpu_affinity_cores("srv1", 0, 8) == []
    assert _select_cpu_affinity_cores("srv1", 8, 8) == []
    assert _select_cpu_affinity_cores("srv1", 12, 8) == []
    assert _select_cpu_affinity_cores("srv1", 2, 1) == []

    cores_a = _select_cpu_affinity_cores("cliente-alpha", 2, 8)
    cores_b = _select_cpu_affinity_cores("cliente-beta", 2, 8)
    assert len(cores_a) == 2
    assert len(cores_b) == 2
    assert all(0 <= c < 8 for c in cores_a + cores_b)
    assert cores_a == _select_cpu_affinity_cores("cliente-alpha", 2, 8)


def test_apply_process_resource_limits_sets_affinity_on_parent_and_children(monkeypatch):
    pm = ProcessManager(instance_id="client-srv-1")
    parent = MagicMock()
    child = MagicMock()
    parent.children.return_value = [child]

    monkeypatch.setattr(psutil, "cpu_count", lambda logical=True: 8)
    monkeypatch.setattr(psutil, "Process", lambda pid: parent)

    applied = pm._apply_process_resource_limits(12345, cpu_cores=2, is_client_owned=True)
    assert len(applied) == 2
    parent.cpu_affinity.assert_called_once_with(applied)
    child.cpu_affinity.assert_called_once_with(applied)


@pytest.mark.asyncio
async def test_start_server_blocks_when_disk_quota_exceeded(tmp_path, monkeypatch):
    pm = ProcessManager(instance_id="default")
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "server.jar").write_bytes(b"fake-jar")

    monkeypatch.setattr(settings, "data_dir", data_dir)
    monkeypatch.setattr(
        settings,
        "runtime_config",
        {"server_name": "DiskTest", "server_type": "paper", "server_file": "server.jar"},
    )
    monkeypatch.setattr(
        pm,
        "_get_effective_quotas",
        lambda: {
            "is_client_owned": True,
            "max_ram_mb": 2048,
            "max_cpu_cores": 2,
            "max_disk_gb": 1.0,
            "server_type": "paper",
        },
    )
    # 1.10 GB used >= 1.05 * 1.0 GB
    monkeypatch.setattr(pm, "get_data_dir_size_bytes", lambda: int(1.10 * 1024 * 1024 * 1024))
    monkeypatch.setattr(pm, "find_running_server_processes", lambda: [])
    monkeypatch.setattr(pm, "get_status", lambda: "OFFLINE")

    tg_alerts = []
    from app.core import admin_notifications

    monkeypatch.setattr(
        admin_notifications,
        "dispatch_admin_telegram_bg",
        lambda *args, **kwargs: tg_alerts.append((args, kwargs)),
    )

    res = await pm.start_server()
    assert res["status"] == "error"
    assert "Cuota de disco superada" in res["message"]
    assert len(tg_alerts) == 1


@pytest.mark.asyncio
async def test_enforce_runtime_quotas_disk_warn_and_stop(monkeypatch):
    pm = ProcessManager(instance_id="srv-disk")
    pm.status = "RUNNING"
    stop_mock = AsyncMock(return_value={"status": "success"})
    monkeypatch.setattr(pm, "stop_server", stop_mock)
    monkeypatch.setattr(pm, "broadcast_message", AsyncMock())
    monkeypatch.setattr(
        pm,
        "_get_effective_quotas",
        lambda: {
            "is_client_owned": True,
            "max_ram_mb": 2048,
            "max_cpu_cores": 2,
            "max_disk_gb": 10.0,
            "server_type": "paper",
        },
    )

    tg_alerts = []
    from app.core import admin_notifications

    monkeypatch.setattr(
        admin_notifications,
        "dispatch_admin_telegram_bg",
        lambda *args, **kwargs: tg_alerts.append((args, kwargs)),
    )

    # 96% -> warning once, cooled down on second call
    r1 = await pm.enforce_runtime_quotas({"status": "RUNNING", "memory_mb": 500.0, "disk_used_mb": 9830.4})
    assert r1["action"] == "warned_disk"
    r2 = await pm.enforce_runtime_quotas({"status": "RUNNING", "memory_mb": 500.0, "disk_used_mb": 9900.0})
    assert r2["action"] == "ok"
    assert len(tg_alerts) == 1
    assert stop_mock.call_count == 0

    # 106% -> immediate clean stop
    r3 = await pm.enforce_runtime_quotas({"status": "RUNNING", "memory_mb": 500.0, "disk_used_mb": 10854.4})
    assert r3["action"] == "stopped_disk"
    assert pm._intentional_stop is True
    assert pm._last_quota_stop_reason == "disk_limit"
    assert stop_mock.await_count == 1
    assert len(tg_alerts) == 2


@pytest.mark.asyncio
async def test_enforce_runtime_quotas_ram_streak_bedrock_and_java(monkeypatch):
    pm = ProcessManager(instance_id="srv-ram")
    pm.status = "RUNNING"
    stop_mock = AsyncMock(return_value={"status": "success"})
    restart_mock = AsyncMock(return_value={"status": "success"})
    monkeypatch.setattr(pm, "stop_server", stop_mock)
    monkeypatch.setattr(pm, "restart_server", restart_mock)
    monkeypatch.setattr(pm, "broadcast_message", AsyncMock())
    monkeypatch.setattr(
        pm,
        "_get_effective_quotas",
        lambda: {
            "is_client_owned": True,
            "max_ram_mb": 1000,
            "max_cpu_cores": 2,
            "max_disk_gb": 10.0,
            "server_type": "bedrock",
        },
    )

    from app.core import admin_notifications
    tg_alerts = []
    monkeypatch.setattr(
        admin_notifications,
        "dispatch_admin_telegram_bg",
        lambda *args, **kwargs: tg_alerts.append((args, kwargs)),
    )

    # Bedrock hard limit = 1000 * 1.15 = 1150 MB.
    # Two spikes then drop -> streak resets, no restart/stop!
    await pm.enforce_runtime_quotas({"status": "RUNNING", "memory_mb": 1200.0, "disk_used_mb": 100.0})
    await pm.enforce_runtime_quotas({"status": "RUNNING", "memory_mb": 1200.0, "disk_used_mb": 100.0})
    assert pm._ram_overage_streak == 2
    await pm.enforce_runtime_quotas({"status": "RUNNING", "memory_mb": 900.0, "disk_used_mb": 100.0})
    assert pm._ram_overage_streak == 0
    assert restart_mock.await_count == 0
    assert stop_mock.await_count == 0

    # 1st sustained overage (3 samples) -> auto-restart attempt 1/2
    for _ in range(3):
        r1 = await pm.enforce_runtime_quotas({"status": "RUNNING", "memory_mb": 1250.0, "disk_used_mb": 100.0})
    assert r1["action"] == "restarted_ram"
    assert r1["attempt"] == 1
    assert restart_mock.await_count == 1
    assert stop_mock.await_count == 0

    # 2nd sustained overage -> auto-restart attempt 2/2
    for _ in range(3):
        r2 = await pm.enforce_runtime_quotas({"status": "RUNNING", "memory_mb": 1250.0, "disk_used_mb": 100.0})
    assert r2["action"] == "restarted_ram"
    assert r2["attempt"] == 2
    assert restart_mock.await_count == 2
    assert stop_mock.await_count == 0

    # 3rd sustained overage within 30 min (persistent issue) -> stops server without restarting
    for _ in range(3):
        r3 = await pm.enforce_runtime_quotas({"status": "RUNNING", "memory_mb": 1250.0, "disk_used_mb": 100.0})
    assert r3["action"] == "stopped_ram"
    assert pm._intentional_stop is True
    assert pm._last_quota_stop_reason == "ram_limit"
    assert stop_mock.await_count == 1
    assert len(tg_alerts) == 3


@pytest.mark.asyncio
async def test_persistent_instance_alerts_survive_reentry_until_dismissed_and_rbac(multi_env, monkeypatch):
    from fastapi.testclient import TestClient
    from app.core.database import db
    from app.main import app

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        r_u1 = admin_client.post("/api/admin/users", json={"username": "alcli1", "password": "Password123!", "role": "client"})
        r_u2 = admin_client.post("/api/admin/users", json={"username": "alcli2", "password": "Password123!", "role": "client"})
        u1_id = r_u1.json()["user"]["id"]
        u2_id = r_u2.json()["user"]["id"]

        r_s1 = admin_client.post("/api/admin/instances", json={"name": "Alert Srv 1", "owner_id": u1_id, "mc_port": 25601})
        r_s2 = admin_client.post("/api/admin/instances", json={"name": "Alert Srv 2", "owner_id": u2_id, "mc_port": 25602})
        s1_id = r_s1.json()["instance"]["id"]
        s2_id = r_s2.json()["instance"]["id"]

        # Trigger persistent alerts via ProcessManager quota stop (deduplicates same alert_type)
        pm1 = ProcessManager(instance_id=s1_id)
        pm1.status = "RUNNING"
        monkeypatch.setattr(pm1, "stop_server", AsyncMock(return_value={"status": "success"}))
        monkeypatch.setattr(pm1, "restart_server", AsyncMock(return_value={"status": "success"}))
        monkeypatch.setattr(pm1, "broadcast_message", AsyncMock())
        monkeypatch.setattr(
            pm1,
            "_get_effective_quotas",
            lambda: {"is_client_owned": True, "max_ram_mb": 1000, "max_cpu_cores": 2, "max_disk_gb": 10.0, "server_type": "bedrock"},
        )
        # Simulate 2 prior restarts so 3rd overage creates ram_limit_stop
        import time as _t
        pm1._ram_auto_restart_timestamps = [_t.time() - 60, _t.time() - 30]
        for _ in range(3):
            await pm1.enforce_runtime_quotas({"status": "RUNNING", "memory_mb": 1300.0, "disk_used_mb": 100.0})

        # Second alert of same type updates existing active alert instead of duplicating
        db.create_instance_alert(s1_id, "ram_limit_stop", "danger", "Servidor detenido por límite de RAM", "Detalle actualizado RAM")
        active = db.list_active_instance_alerts(s1_id)
        assert len(active) == 1
        alert_id = active[0]["id"]

        # Client 1 sees the alert on every panel visit until manually dismissed
        with TestClient(app) as c1:
            assert c1.post("/api/auth/login", json={"username": "alcli1", "password": "Password123!"}).status_code == 200
            for _ in range(2):
                page = c1.get(f"/?server={s1_id}")
                assert page.status_code == 200
                assert "Servidor detenido por límite de RAM" in page.text
                assert "Detalle actualizado RAM" in page.text
                api_al = c1.get("/api/server/alerts", headers={"X-Dockraft-Instance": s1_id})
                assert api_al.status_code == 200
                assert len(api_al.json()["alerts"]) == 1

            # Client 2 cannot dismiss Client 1's alert
            with TestClient(app) as c2:
                assert c2.post("/api/auth/login", json={"username": "alcli2", "password": "Password123!"}).status_code == 200
                r_forbid = c2.post(f"/api/server/alerts/{alert_id}/dismiss", headers={"X-Dockraft-Instance": s2_id})
                assert r_forbid.status_code == 404

            # Client 1 manually dismisses the alert -> disappears on subsequent visits
            r_dis = c1.post(f"/api/server/alerts/{alert_id}/dismiss", headers={"X-Dockraft-Instance": s1_id})
            assert r_dis.status_code == 200
            assert c1.get("/api/server/alerts", headers={"X-Dockraft-Instance": s1_id}).json()["alerts"] == []
            page_after = c1.get(f"/?server={s1_id}")
            assert "Detalle actualizado RAM" not in page_after.text


@pytest.mark.asyncio
async def test_restart_blocked_and_disk_quota_exceeded_exposed_in_stats_and_hub(multi_env, monkeypatch):
    from fastapi.testclient import TestClient
    from app.core.database import db
    from app.core.instance_registry import instance_registry
    from app.main import app

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        r_u = admin_client.post("/api/admin/users", json={"username": "disklockcli", "password": "Password123!", "role": "client"})
        uid = r_u.json()["user"]["id"]
        r_s = admin_client.post(
            "/api/admin/instances",
            json={"name": "DiskLock Srv", "owner_id": uid, "mc_port": 25603, "max_disk_gb": 1.0},
        )
        sid = r_s.json()["instance"]["id"]

        rt = instance_registry.get(sid)
        monkeypatch.setattr(rt.process_manager, "get_data_dir_size_bytes", lambda sync=False: int(1.10 * 1024 * 1024 * 1024))
        monkeypatch.setattr(rt.process_manager, "get_status", lambda: "RUNNING")
        stop_mock = AsyncMock(return_value={"status": "success"})
        monkeypatch.setattr(rt.process_manager, "stop_server", stop_mock)

        # restart_server blocks, stops running server, and creates persistent alert
        res = await rt.process_manager.restart_server()
        assert res["status"] == "error"
        assert "Cuota de disco superada" in res["message"]
        assert stop_mock.await_count == 1
        assert len(db.list_active_instance_alerts(sid)) == 1

        # Hub API exposes disk_quota_exceeded=True and /api/server/restart returns HTTP 400
        hub_list = admin_client.get("/api/admin/instances").json()["instances"]
        row = next(x for x in hub_list if x["id"] == sid)
        assert row["disk_quota_exceeded"] is True

        r_api_restart = admin_client.post("/api/server/restart", headers={"X-Dockraft-Instance": sid})
        assert r_api_restart.status_code == 400
        assert "Cuota de disco superada" in r_api_restart.json()["detail"]


def test_per_instance_disk_isolation_and_symlink_skip(multi_env, monkeypatch):
    import time
    from pathlib import Path
    from app.core.instance_context import instance_scope
    from app.core.instance_registry import instance_registry

    def_dir = multi_env / "disk_default"
    srv_b_dir = multi_env / "disk_srv_b"
    outside_file = multi_env / "outside_huge.bin"
    def_dir.mkdir(parents=True, exist_ok=True)
    srv_b_dir.mkdir(parents=True, exist_ok=True)
    (def_dir / "a.bin").write_bytes(b"x" * 1024)
    (srv_b_dir / "b.bin").write_bytes(b"y" * 50000)
    outside_file.write_bytes(b"z" * 900000)
    try:
        (srv_b_dir / "link_out.bin").symlink_to(outside_file)
    except (OSError, NotImplementedError):
        pass

    rt_b = instance_registry.get("srv-b")
    rt_b.data_dir = srv_b_dir
    rt_b.process_manager._last_disk_check = 0.0
    rt_b.process_manager._cached_disk_bytes = 0
    monkeypatch.setattr(settings, "_default_data_dir", def_dir)

    with instance_scope("srv-b"):
        # Background thread must still measure srv_b_dir, NOT default's 1024 bytes!
        rt_b.process_manager.get_data_dir_size_bytes(sync=False)
        for _ in range(40):
            if rt_b.process_manager._last_disk_check > 0 and not rt_b.process_manager._disk_check_running:
                break
            time.sleep(0.05)
        assert rt_b.process_manager._cached_disk_bytes == 50000
        assert rt_b.process_manager.get_data_dir_size_bytes(sync=True) == 50000


def test_process_detection_respects_boundaries_and_instance_env(tmp_path, monkeypatch):
    srv1_dir = tmp_path / "instances" / "srv" / "data"
    srv2_dir = tmp_path / "instances" / "srv-2" / "data"
    srv1_dir.mkdir(parents=True, exist_ok=True)
    srv2_dir.mkdir(parents=True, exist_ok=True)

    pm = ProcessManager(instance_id="srv")
    monkeypatch.setattr(settings, "data_dir", srv1_dir)
    monkeypatch.setattr(settings, "_default_data_dir", tmp_path / "default_data")

    p_other = MagicMock()
    p_other.pid = 9001
    p_other.info = {"pid": 9001, "name": "java", "cmdline": ["java", "-jar", "paper.jar", "nogui"]}
    p_other.cwd.return_value = str(srv2_dir)
    p_other.environ.return_value = {"DOCKRAFT_INSTANCE_ID": "srv-2"}

    p_mine = MagicMock()
    p_mine.pid = 9002
    p_mine.info = {"pid": 9002, "name": "java", "cmdline": ["java", "-jar", "paper.jar", "nogui"]}
    p_mine.cwd.return_value = str(srv1_dir)
    p_mine.environ.return_value = {"DOCKRAFT_INSTANCE_ID": "srv"}

    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: [p_other, p_mine])
    found = pm.find_running_server_processes()
    assert [p.pid for p in found] == [9002]


def test_cpu_percent_normalizes_by_assigned_cores_and_tracks_child_tree(monkeypatch):
    pm = ProcessManager(instance_id="srv-cpu")
    parent = MagicMock()
    parent.pid = 5001
    parent.cpu_percent.side_effect = [0.0, 0.0, 10.0]
    parent.memory_info.return_value = MagicMock(rss=100 * 1024 * 1024)

    child = MagicMock()
    child.pid = 5002
    child.cpu_percent.side_effect = [0.0, 190.0]
    child.memory_info.return_value = MagicMock(rss=400 * 1024 * 1024)
    parent.children.return_value = [child]

    monkeypatch.setattr(psutil, "cpu_count", lambda logical=True: 8)
    monkeypatch.setattr(psutil, "Process", lambda pid: parent)

    quotas = {"max_cpu_cores": 2, "max_ram_mb": 2048, "max_disk_gb": 10.0, "is_client_owned": True, "server_type": "forge"}
    # 1st call primes parent & child
    pm._sample_process_cpu_ram(5001, quotas)
    # Bypass 1.2s cache for 2nd sample
    pm._last_proc_sample_ts = 0.0
    cpu_pct, ram_mb = pm._sample_process_cpu_ram(5001, quotas)
    # 10 + 190 = 200% across 2 assigned cores -> 100.0% (not 25.0%)
    assert cpu_pct == 100.0
    assert ram_mb == 500.0


def test_client_status_hides_global_host_metrics(multi_env):
    from pathlib import Path
    from fastapi.testclient import TestClient
    from app.core.database import db
    from app.main import app

    with TestClient(app) as admin_client:
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        r_u = admin_client.post("/api/admin/users", json={"username": "privcli", "password": "Password123!", "role": "client"})
        uid = r_u.json()["user"]["id"]
        r_s = admin_client.post(
            "/api/admin/instances",
            json={"name": "Priv Srv", "owner_id": uid, "mc_port": 25604, "max_ram_mb": 1536, "max_cpu_cores": 2},
        )
        sid = r_s.json()["instance"]["id"]
        inst_data = Path(db.get_instance(sid)["data_dir"])
        inst_data.mkdir(parents=True, exist_ok=True)
        (inst_data / "server.jar").write_bytes(b"jar")

        with TestClient(app) as c_cli:
            assert c_cli.post("/api/auth/login", json={"username": "privcli", "password": "Password123!"}).status_code == 200
            st = c_cli.get("/api/server/status", headers={"X-Dockraft-Instance": sid}).json()
            assert st["assigned_memory_mb"] == 1536.0
            assert st["host_memory_total_mb"] == 1536.0
            assert st["host_cpu_percent"] == st["cpu_percent"]
            assert st["assigned_cpu_cores"] == 2


