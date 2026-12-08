import asyncio
import sys
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import psutil
import pytest

from app.config import settings
from app.core.backup_manager import BackupManager
from app.core.database import db
from app.core.downloader import DownloadManager
from app.core.java_manager import JavaManager
from app.core.process_manager import ProcessManager
from app.core.server_properties import (
    ensure_initial_server_properties,
    update_server_properties_port,
    update_velocity_toml_port,
)
from app.core.task_scheduler import TaskScheduler


@pytest.fixture
def isolated_pm_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    backups_dir = tmp_path / "backups"
    state_dir = tmp_path / "state"
    data_dir.mkdir(parents=True, exist_ok=True)
    backups_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(settings, "_default_data_dir", data_dir)
    monkeypatch.setattr(settings, "_default_backups_dir", backups_dir)
    monkeypatch.setattr(settings, "instance_dir", tmp_path)
    monkeypatch.setattr(settings, "multi_instance", False)
    old_db_path = db.db_path
    db.rebind(state_dir / "dockraft.db")
    db.bootstrap_and_migrate(settings)
    yield tmp_path
    db.rebind(old_db_path)


@pytest.mark.asyncio
async def test_task_scheduler_pre_command_delay_and_post_command(isolated_pm_env, monkeypatch):
    from app.core import task_scheduler as ts_mod

    scheduler = TaskScheduler(instance_id="default")
    created = scheduler.create_task({
        "name": "Reinicio con aviso",
        "action": "restart",
        "pre_command": "say El servidor se reiniciará en 1 minuto",
        "pre_command_delay_seconds": 60,
        "post_command": "say Servidor listo",
        "schedule_type": "interval",
        "interval_value": 1,
        "interval_unit": "days",
        "backup_policy_id": "pol-1",
    })
    assert created["pre_command"] == "say El servidor se reiniciará en 1 minuto"
    assert created["pre_command_delay_seconds"] == 60
    assert created["post_command"] == "say Servidor listo"
    assert created["backup_policy_id"] == "pol-1"

    # Clamping upper bound, then restore to 60s and verify SQLite reload persistence
    updated = scheduler.update_task(created["id"], {"pre_command_delay_seconds": 9999})
    assert updated["pre_command_delay_seconds"] == 3600
    scheduler.update_task(created["id"], {"pre_command_delay_seconds": 60})

    reloaded = TaskScheduler(instance_id="default")
    reloaded_task = reloaded.get_task(created["id"])
    assert reloaded_task is not None
    assert reloaded_task["pre_command"] == "say El servidor se reiniciará en 1 minuto"
    assert reloaded_task["pre_command_delay_seconds"] == 60
    assert reloaded_task["post_command"] == "say Servidor listo"
    assert reloaded_task["backup_policy_id"] == "pol-1"

    events = []
    monkeypatch.setattr(ts_mod.process_manager, "is_installed", lambda: True)
    monkeypatch.setattr(ts_mod.process_manager, "get_status", lambda: "RUNNING")

    async def fake_send(cmd, user="admin", echo=True):
        events.append(("cmd", cmd))

    async def fake_restart():
        events.append(("restart", None))
        return {"status": "success"}

    async def fake_sleep(sec):
        events.append(("sleep", sec))

    monkeypatch.setattr(ts_mod.process_manager, "send_command", fake_send)
    monkeypatch.setattr(ts_mod.process_manager, "restart_server", fake_restart)
    monkeypatch.setattr(ts_mod.asyncio, "sleep", fake_sleep)

    res = await scheduler.execute_task_action(created)
    assert res["status"] == "success"
    assert events == [
        ("cmd", "say El servidor se reiniciará en 1 minuto"),
        ("sleep", 60),
        ("restart", None),
        ("cmd", "say Servidor listo"),
    ]


def test_backup_policy_pre_command_delay_persistence(isolated_pm_env):
    bm = BackupManager()
    saved = bm.save_policy({
        "id": "default",
        "name": "Con aviso",
        "scope": "full",
        "pre_command": "say Backup en 15s",
        "pre_command_delay_seconds": 15,
        "post_command": "say Backup listo",
    })
    assert saved["pre_command_delay_seconds"] == 15
    fetched = bm.get_policy(saved["id"])
    assert fetched["pre_command_delay_seconds"] == 15
    assert int(settings.runtime_config.get("backup_pre_command_delay_seconds", 0)) == 15


@pytest.mark.asyncio
async def test_crash_loop_protection_retries_then_pauses_and_alerts(isolated_pm_env, monkeypatch):
    from app.core import admin_notifications

    pm = ProcessManager(instance_id="default")
    settings.save_runtime_config({
        "crash_detection": True,
        "crash_max_retries": 2,
        "crash_window_seconds": 900,
        "crash_restart_delay_seconds": 7,
    })

    scheduled = []

    def fake_create_task(coro):
        scheduled.append(coro)
        coro.close()
        m = MagicMock()
        m.done.return_value = True
        return m

    tg_mock = MagicMock()
    monkeypatch.setattr(admin_notifications, "dispatch_admin_telegram_bg", tg_mock)
    monkeypatch.setattr(pm, "is_disk_quota_exceeded", lambda: False)
    monkeypatch.setattr(asyncio, "create_task", fake_create_task)

    async def simulate_crash():
        proc = MagicMock()
        proc.returncode = 1
        proc.wait = AsyncMock(return_value=1)
        proc.stdout = MagicMock()
        proc.stdout.readline = AsyncMock(return_value=b"")
        pm.process = proc
        pm.status = "RUNNING"
        pm._intentional_stop = False
        await pm._process_supervisor()

    # Crash 1 and Crash 2 trigger auto-restart
    await simulate_crash()
    assert len(pm._recent_crashes) == 1
    assert len(scheduled) == 1

    await simulate_crash()
    assert len(pm._recent_crashes) == 2
    assert len(scheduled) == 2

    # Crash 3 exceeds max_retries=2 -> pauses auto-restart, creates persistent alert & Telegram alert
    await simulate_crash()
    assert len(scheduled) == 2
    alerts = db.list_active_instance_alerts("default")
    assert any(a["alert_type"] == "crash_loop_stopped" for a in alerts)
    assert any("Crash-Loop detenido" in str(c.args) for c in tg_mock.call_args_list)


@pytest.mark.asyncio
async def test_crash_autostart_skipped_on_disk_quota_exceeded(isolated_pm_env, monkeypatch):
    pm = ProcessManager(instance_id="default")
    settings.save_runtime_config({"crash_detection": True})
    monkeypatch.setattr(pm, "is_disk_quota_exceeded", lambda: True)

    called = []
    monkeypatch.setattr(asyncio, "create_task", lambda c: called.append(c))

    proc = MagicMock()
    proc.returncode = 1
    proc.wait = AsyncMock(return_value=1)
    proc.stdout = MagicMock()
    proc.stdout.readline = AsyncMock(return_value=b"")
    pm.process = proc
    pm.status = "RUNNING"
    pm._intentional_stop = False
    await pm._process_supervisor()

    assert len(called) == 0
    assert pm._recent_crashes == []


@pytest.mark.asyncio
async def test_velocity_proxy_runtime_and_port_sync(isolated_pm_env, monkeypatch):
    monkeypatch.delenv("MC_PORT", raising=False)
    data_dir = Path(settings.data_dir)
    jar_path = data_dir / "server.jar"
    jar_path.write_bytes(b"velocity")
    toml_path = data_dir / "velocity.toml"
    toml_path.write_text('config-version = "2.7"\nbind = "0.0.0.0:25577"\nmotd = "Test"\n', encoding="utf-8")

    # Java recommendation for Velocity 3.x
    assert JavaManager.get_recommended_java("3.4.0-SNAPSHOT") == 21

    # velocity.toml port sync without creating server.properties
    ensure_initial_server_properties(data_dir, server_type="velocity", instance_dir=isolated_pm_env)
    assert not (data_dir / "server.properties").exists()
    assert 'bind = "0.0.0.0:25565"' in toml_path.read_text(encoding="utf-8")

    # Fresh empty directory creates velocity.toml with bound port and NO server.properties
    fresh_dir = isolated_pm_env / "vel_fresh"
    fresh_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("MC_PORT", "25579")
    ensure_initial_server_properties(fresh_dir, server_type="velocity", server_name="Red Velocity", instance_dir=isolated_pm_env)
    assert not (fresh_dir / "server.properties").exists()
    assert (fresh_dir / "velocity.toml").is_file()
    assert 'bind = "0.0.0.0:25579"' in (fresh_dir / "velocity.toml").read_text(encoding="utf-8")

    monkeypatch.delenv("MC_PORT", raising=False)
    prev = update_server_properties_port(data_dir / "server.properties", 25566, server_type="velocity")
    assert prev == 25565
    assert 'bind = "0.0.0.0:25566"' in toml_path.read_text(encoding="utf-8")

    # ProcessManager start_server omits nogui and stop_server sends shutdown
    settings.save_runtime_config({"server_type": "velocity", "server_file": "server.jar", "aikar_flags": True})
    pm = ProcessManager(instance_id="default")

    captured_cmd = []
    fake_proc = MagicMock()
    fake_proc.pid = 4242
    fake_proc.returncode = None
    fake_proc.stdin = MagicMock()
    fake_proc.stdin.write = MagicMock()
    fake_proc.stdin.drain = AsyncMock()
    fake_proc.stdout = MagicMock()
    fake_proc.stdout.readline = AsyncMock(return_value=b"")
    fake_proc.wait = AsyncMock(return_value=0)

    async def fake_exec(*args, **kwargs):
        captured_cmd.extend(args)
        return fake_proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(pm, "find_running_server_processes", lambda: [])
    monkeypatch.setattr(pm, "_apply_process_resource_limits", lambda *a, **kw: [])
    monkeypatch.setattr(pm, "_process_supervisor", AsyncMock())

    res = await pm.start_server()
    assert res["status"] == "success"
    assert "nogui" not in captured_cmd
    assert "-XX:G1HeapRegionSize=4M" in captured_cmd
    direct_flags = [a for a in captured_cmd if a.startswith("-XX:MaxDirectMemorySize=")]
    assert len(direct_flags) == 1
    assert "." not in direct_flags[0]
    assert direct_flags[0].endswith("M")
    assert not (data_dir / "eula.txt").exists()

    sent_cmds = []
    monkeypatch.setattr(pm, "send_command", AsyncMock(side_effect=lambda c, **kw: sent_cmds.append(c)))
    stop_res = await pm.stop_server()
    assert stop_res["status"] == "success"
    assert sent_cmds == ["shutdown"]


def test_velocity_process_detection_and_snapshot_classification(tmp_path, monkeypatch):
    srv_dir = tmp_path / "vel"
    srv_dir.mkdir(parents=True, exist_ok=True)
    pm = ProcessManager(instance_id="vel")
    monkeypatch.setattr(settings, "data_dir", srv_dir)

    p = MagicMock()
    p.pid = 8181
    p.info = {"pid": 8181, "name": "java", "cmdline": ["java", "-jar", "velocity-3.4.0.jar"]}
    p.cwd.return_value = str(srv_dir)
    p.environ.return_value = {"DOCKRAFT_INSTANCE_ID": "vel"}
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: [p])
    assert [proc.pid for proc in pm.find_running_server_processes()] == [8181]

    # Downloader snapshot fallback for velocity when no STABLE build exists
    dl = DownloadManager()

    class FakeResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
        def raise_for_status(self):
            pass
        def json(self):
            return self._data

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            pass
        async def get(self, url):
            if url.endswith("/builds/latest"):
                return FakeResp(200, {"channel": "ALPHA"})
            return FakeResp(200, {"versions": {"3.0": ["3.4.0-SNAPSHOT"]}})

    import httpx
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    classified = asyncio.run(dl.get_paper_classified_versions("velocity"))
    assert classified["latest_stable"] == "3.4.0-SNAPSHOT"


@pytest.mark.asyncio
async def test_jvm_max_direct_memory_flag_is_integer(tmp_path, monkeypatch):
    """Regression test: -XX:MaxDirectMemorySize must be an integer (e.g. 1536M, never 1536.0M)."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "server.jar").write_bytes(b"fake-jar")
    (data_dir / "eula.txt").write_text("eula=true\n", encoding="utf-8")

    db_path = tmp_path / "dockraft.db"
    orig_db = db.db_path
    db.rebind(db_path)
    monkeypatch.setattr(settings, "data_dir", data_dir)
    monkeypatch.setattr(settings, "_default_data_dir", data_dir)
    monkeypatch.setattr(settings, "backups_dir", tmp_path / "backups")
    monkeypatch.setattr(settings, "_default_backups_dir", tmp_path / "backups")
    db.bootstrap_and_migrate(settings)
    try:
        settings.save_runtime_config({
            "server_type": "paper",
            "server_file": "server.jar",
            "min_ram": "2G",
            "max_ram": "6G",
            "aikar_flags": True,
        })
        pm = ProcessManager(instance_id="default")
        captured_cmd = []
        fake_proc = MagicMock()
        fake_proc.pid = 5151
        fake_proc.returncode = None
        fake_proc.stdin = MagicMock()
        fake_proc.stdout = MagicMock()
        fake_proc.stdout.readline = AsyncMock(return_value=b"")

        async def fake_exec(*args, **kwargs):
            captured_cmd.extend(args)
            return fake_proc

        monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
        monkeypatch.setattr(pm, "find_running_server_processes", lambda: [])
        monkeypatch.setattr(pm, "_apply_process_resource_limits", lambda *a, **kw: [])
        monkeypatch.setattr(pm, "_process_supervisor", AsyncMock())

        res = await pm.start_server()
        assert res["status"] == "success"
        assert "-XX:MaxDirectMemorySize=1536M" in captured_cmd
        assert not any(".0M" in str(a) for a in captured_cmd)

        # Also verify Forge/NeoForge user_jvm_args.txt writer
        (data_dir / "run.sh").write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
        settings.save_runtime_config({
            "server_type": "neoforge",
            "server_file": "run.sh",
            "min_ram": "2G",
            "max_ram": "6G",
        })
        pm.process = None
        pm.status = "OFFLINE"
        res2 = await pm.start_server()
        assert res2["status"] == "success"
        jvm_args_txt = (data_dir / "user_jvm_args.txt").read_text(encoding="utf-8")
        assert "-XX:MaxDirectMemorySize=1536M" in jvm_args_txt
        assert ".0M" not in jvm_args_txt
    finally:
        db.rebind(orig_db)
