import os
import tempfile
import zipfile
from unittest.mock import patch, MagicMock
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.activity_manager import ActivityManager
from app.core.downloader import verify_file_integrity
from app.core.security import get_current_user, create_session_token
from app.main import app

@pytest.fixture
def client():
    app.dependency_overrides[get_current_user] = lambda: True
    c = TestClient(app)
    c.cookies.set("dockraft_session", create_session_token())
    yield c
    app.dependency_overrides.clear()

@pytest.fixture
def temp_activity_mgr(tmp_path):
    log_file = tmp_path / "test_activity_logs.json"
    mgr = ActivityManager(log_file=str(log_file), max_entries=10)
    return mgr

def test_activity_manager_logging_and_filtering(temp_activity_mgr):
    mgr = temp_activity_mgr

    # Log several actions across categories
    mgr.log("console", "Comando ejecutado", "list", user="admin", status="success")
    mgr.log("console", "Comando ejecutado", "op Steve", user="admin", status="success")
    mgr.log("server", "Inicio de servidor", "Servidor iniciado en puerto 25565", user="system", status="success")
    mgr.log("backup", "Copia creada", "backup_manual_123.zip", user="admin", status="success")
    mgr.log("update", "Actualización aplicada", "Actualizado a 1.21.4", user="admin", status="success")

    # Verify counts
    res_all = mgr.get_logs()
    assert res_all["total"] == 5
    assert res_all["counts"]["console"] == 2
    assert res_all["counts"]["server"] == 1
    assert res_all["counts"]["backup"] == 1

    # Filter by category
    res_console = mgr.get_logs(category="console")
    assert res_console["total"] == 2
    assert all(item["category"] == "console" for item in res_console["logs"])

    # Search filter
    res_search = mgr.get_logs(search="Steve")
    assert res_search["total"] == 1
    assert "Steve" in res_search["logs"][0]["details"]

def test_activity_manager_ring_buffer(temp_activity_mgr):
    mgr = temp_activity_mgr # max_entries = 10
    for i in range(15):
        mgr.log("console", "cmd", f"say message {i}")

    res = mgr.get_logs()
    assert res["total"] == 10
    # Newest should be 'say message 14'
    assert res["logs"][0]["details"] == "say message 14"

def test_activity_manager_exports_and_clear(temp_activity_mgr):
    mgr = temp_activity_mgr
    mgr.log("console", "Comando", "whitelist add Alex", user="marcus", status="success")
    mgr.log("backup", "Respaldo", "pre-update.zip", user="system", status="info")

    csv_data = mgr.export_logs(format_type="csv")
    assert "whitelist add Alex" in csv_data
    assert "timestamp,category,action" in csv_data

    json_data = mgr.export_logs(format_type="json")
    assert "pre-update.zip" in json_data

    txt_data = mgr.export_logs(format_type="txt")
    assert "DOCKRAFT - REGISTRO DE AUDITORÍA" in txt_data

    # Clear logs
    mgr.clear_logs()
    assert mgr.get_logs()["total"] == 0

def test_downloader_integrity_verification(tmp_path):
    # 1. Non-existent file
    with pytest.raises(ValueError, match="no existe"):
        verify_file_integrity(str(tmp_path / "non_existent.jar"))

    # 2. Too small file (< 512 KB for jar)
    tiny_jar = tmp_path / "tiny.jar"
    tiny_jar.write_bytes(b"PK\x03\x04" + b"\x00" * 100)
    with pytest.raises(ValueError, match="incompleto o truncado"):
        verify_file_integrity(str(tiny_jar), expected_type="paper")

    # 3. Corrupted ZIP (magic bytes OK, but truncated archive)
    corrupt_jar = tmp_path / "corrupt.jar"
    corrupt_jar.write_bytes(b"PK\x03\x04" + b"\x00" * 600000)
    with pytest.raises(ValueError, match="corrupto o dañado"):
        verify_file_integrity(str(corrupt_jar), expected_type="paper")

    # 4. Valid ZIP / JAR (using random bytes so compressed file exceeds 512 KB)
    valid_jar = tmp_path / "valid.jar"
    with zipfile.ZipFile(str(valid_jar), "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
        zf.writestr("content.bin", os.urandom(600000))
    assert verify_file_integrity(str(valid_jar), expected_type="paper") is True

def test_api_activity_endpoints(client):
    # Auth is provided via authenticated client fixture
    res = client.get("/api/activity/logs")
    assert res.status_code == 200
    data = res.json()
    assert "logs" in data
    assert "counts" in data

    # Export
    res_export = client.get("/api/activity/export?format=csv")
    assert res_export.status_code == 200
    assert "text/csv" in res_export.headers.get("content-type", "")

@pytest.mark.asyncio
async def test_update_server_workflow_with_safe_shutdown_and_backup(tmp_path, client):

    with patch("app.main.process_manager") as mock_pm, \
         patch("app.main.backup_manager") as mock_bm, \
         patch("app.main.downloader") as mock_dl, \
         patch("app.main.activity_manager") as mock_act, \
         patch("app.main._is_server_installed", return_value=True), \
         patch.object(settings, "runtime_config", {"server_type": "paper", "server_version": "1.21.3"}):

        status_val = "RUNNING"
        def get_stat():
            return status_val

        mock_pm.get_status.side_effect = get_stat
        mock_pm.is_running.return_value = True

        async def fake_send_cmd(*args, **kwargs): return True
        async def fake_stop():
            nonlocal status_val
            status_val = "OFFLINE"
            return True
        async def fake_start():
            nonlocal status_val
            status_val = "RUNNING"
            return True
        def fake_backup(*args, **kwargs): return {"filename": "pre-update-1.21.4.zip"}
        async def fake_dl(*args, **kwargs): return tmp_path / "server.jar"
        async def fake_broadcast(*args, **kwargs): pass
        async def fake_paper_build(proj, ver): return {"download_url": "https://example.com/paper-1.21.4.jar"}

        mock_pm.send_command.side_effect = fake_send_cmd
        mock_pm.stop_server.side_effect = fake_stop
        mock_pm.start_server.side_effect = fake_start
        mock_pm.broadcast_message.side_effect = fake_broadcast
        mock_bm.create_backup.side_effect = fake_backup
        mock_dl.download_file.side_effect = fake_dl
        mock_dl.get_paper_latest_build.side_effect = fake_paper_build

        tasks_to_run = []
        def capture_task(coro):
            tasks_to_run.append(coro)
            return MagicMock()

        with patch("asyncio.create_task", side_effect=capture_task), \
             patch("asyncio.sleep", return_value=None):
            res = client.post("/api/installer/update", json={"version": "1.21.4"})
            assert res.status_code == 200
            data = res.json()
            assert data["status"] == "started"
            assert data["auto_stopping"] is True

            # Run the captured background safe_update_pipeline
            assert len(tasks_to_run) == 1
            await tasks_to_run[0]

            # Verify safe shutdown: save-all command sent, stop_server called
            mock_pm.send_command.assert_called_with("save-all", echo=False)
            mock_pm.stop_server.assert_called_once()

            # Verify automatic safety backup was created
            mock_bm.create_backup.assert_called_once()
            assert "pre-update-1.21.4" in mock_bm.create_backup.call_args[1].get("tag")

            # Verify integrity verified download was initiated
            mock_dl.download_file.assert_called_once()
            assert mock_dl.download_file.call_args[1].get("verify_integrity") is True

            # Verify server was auto-restarted
            mock_pm.start_server.assert_called_once()

            # Verify activity logged
            assert any(call[1].get("category") == "update" or "update" in str(call) for call in mock_act.log.call_args_list)

def test_activity_manager_7_day_retention(temp_activity_mgr):
    import time
    mgr = temp_activity_mgr
    now = time.time()

    # Add an entry from 10 days ago (expired)
    old_entry = mgr.log("console", "Old Command", "help", status="success")
    old_entry["created_at"] = now - (10 * 86400)

    # Add an entry from 8 days ago (expired)
    old_entry_2 = mgr.log("server", "Old Event", "restart", status="info")
    old_entry_2["created_at"] = now - (8 * 86400)

    # Add an entry from 2 days ago (retained)
    recent_entry = mgr.log("console", "Recent Command", "list", status="success")
    recent_entry["created_at"] = now - (2 * 86400)

    # Add an entry from today (retained)
    mgr.log("console", "Today Command", "say hello", status="success")

    # Query logs; expired entries should be pruned automatically
    res = mgr.get_logs()
    assert res["total"] == 2
    actions = [e["action"] for e in res["logs"]]
    assert "Today Command" in actions
    assert "Recent Command" in actions
    assert "Old Command" not in actions
    assert "Old Event" not in actions

@pytest.mark.asyncio
async def test_send_command_offline_logging():
    from app.core.process_manager import process_manager
    from app.core.activity_manager import activity_manager

    # Ensure process is None
    process_manager.process = None
    process_manager.status = "OFFLINE"

    with patch.object(activity_manager, "log") as mock_log, \
         patch.object(process_manager, "broadcast_message") as mock_broadcast:
        res = await process_manager.send_command("list", echo=True)
        assert res["status"] == "error"
        assert "Server is not running" in res["message"]

        # Verify it logged to activity_manager
        mock_log.assert_called_once_with(
            category="console",
            action="Comando no ejecutado",
            details="list",
            user="admin",
            status="warning"
        )

def test_api_installer_builds_endpoint(client):
    with patch("app.main._is_server_installed", return_value=True), \
         patch.object(settings, "runtime_config", {"server_type": "paper", "server_version": "1.21.4", "server_build": 186}), \
         patch("app.main.downloader.get_paper_build_list") as mock_list:

        mock_list.return_value = [
            {"id": 188, "channel": "STABLE", "time": "2026-10-14T20:00:00Z", "summary": "Fix pod decoration"},
            {"id": 186, "channel": "STABLE", "time": "2026-10-14T19:00:00Z", "summary": "Initial 1.21.4"}
        ]

        res = client.get("/api/installer/builds?version=1.21.4")
        assert res.status_code == 200
        data = res.json()
        assert data["server_type"] == "paper"
        assert data["version"] == "1.21.4"
        assert data["current_build"] == 186
        assert data["latest_build"] == 188
        assert len(data["builds"]) == 2
        assert data["builds"][0]["id"] == 188

@pytest.mark.asyncio
async def test_update_server_with_explicit_build(tmp_path, client):
    with patch("app.main.process_manager") as mock_pm, \
         patch("app.main.backup_manager") as mock_bm, \
         patch("app.main.downloader") as mock_dl, \
         patch("app.main.activity_manager") as mock_act, \
         patch("app.main._is_server_installed", return_value=True), \
         patch.object(settings, "runtime_config", {"server_type": "paper", "server_version": "1.21.4", "server_build": 186}):

        mock_pm.get_status.return_value = "OFFLINE"
        mock_pm.is_running.return_value = False

        async def fake_dl(*args, **kwargs): return tmp_path / "server.jar"
        async def fake_broadcast(*args, **kwargs): pass
        async def fake_paper_build(proj, ver, build_id):
            return {"build": build_id, "download_url": f"https://example.com/paper-{ver}-{build_id}.jar"}

        mock_pm.broadcast_message.side_effect = fake_broadcast
        mock_bm.create_backup.return_value = {"filename": "pre-update-1.21.4-b188.zip"}
        mock_dl.download_file.side_effect = fake_dl
        mock_dl.get_paper_build.side_effect = fake_paper_build

        tasks_to_run = []
        def capture_task(coro):
            tasks_to_run.append(coro)
            return MagicMock()

        with patch("asyncio.create_task", side_effect=capture_task), \
             patch("asyncio.sleep", return_value=None):
            res = client.post("/api/installer/update", json={"version": "1.21.4", "build": 188})
            assert res.status_code == 200
            data = res.json()
            assert data["status"] == "started"

            assert len(tasks_to_run) == 1
            await tasks_to_run[0]

            # Verify get_paper_build was called with explicit build_id 188
            mock_dl.get_paper_build.assert_called_once_with("paper", "1.21.4", 188)

            # Verify pre-backup tag has build suffix
            mock_bm.create_backup.assert_called_once()
            assert "pre-update-1.21.4-b188" in mock_bm.create_backup.call_args[1].get("tag")

            # Verify activity logged mentions Build #188
            assert any("Build #188" in str(call) for call in mock_act.log.call_args_list)


@pytest.mark.asyncio
async def test_update_server_tracks_pre_post_stages_blocks_concurrent_and_resets_completed(tmp_path, client):
    import io
    from contextlib import ExitStack

    with ExitStack() as stack:
        mock_pm = stack.enter_context(patch("app.main.process_manager"))
        mock_bm = stack.enter_context(patch("app.main.backup_manager"))
        mock_dl = stack.enter_context(patch("app.main.downloader"))
        stack.enter_context(patch("app.main.activity_manager"))
        stack.enter_context(patch("app.main._is_server_installed", return_value=True))
        stack.enter_context(patch.object(settings, "runtime_config", {"server_type": "paper", "server_version": "26.3", "server_build": 249}))
        stack.enter_context(patch.object(settings, "save_runtime_config"))
        stack.enter_context(patch("app.routers.installer._background_tasks", set()))

        mock_dl.active_download = {"status": "idle", "percent": 0}
        status_val = "RUNNING"
        mock_pm.get_status.side_effect = lambda: status_val

        async def fake_send_cmd(*args, **kwargs): pass
        async def fake_broadcast(*args, **kwargs): pass
        async def fake_stop():
            nonlocal status_val
            status_val = "OFFLINE"
            return True
        async def fake_start():
            nonlocal status_val
            status_val = "RUNNING"
            return True
        async def fake_paper_build(proj, ver, build_id):
            return {"build": build_id, "download_url": f"https://fill-data.papermc.io/paper-{ver}-{build_id}.jar"}

        observed_stages = []

        def fake_backup(*args, **kwargs):
            observed_stages.append(("backup", dict(mock_dl.active_download)))
            return {"status": "success", "filename": "pre-update-26.3-b253.zip"}

        async def fake_dl(*args, **kwargs):
            observed_stages.append(("download_kwargs", kwargs.get("complete_on_finish")))
            mock_dl.active_download = {
                "file": "server.jar",
                "total": 100,
                "downloaded": 100,
                "percent": 100,
                "status": "completed" if kwargs.get("complete_on_finish", True) else "installing",
            }
            return tmp_path / "server.jar"

        mock_pm.send_command.side_effect = fake_send_cmd
        mock_pm.broadcast_message.side_effect = fake_broadcast
        mock_pm.stop_server.side_effect = fake_stop
        mock_pm.start_server.side_effect = fake_start
        mock_bm.create_backup.side_effect = fake_backup
        mock_dl.download_file.side_effect = fake_dl
        mock_dl.get_paper_build.side_effect = fake_paper_build

        tasks_to_run = []
        def capture_task(coro):
            tasks_to_run.append(coro)
            return MagicMock()

        with patch("asyncio.create_task", side_effect=capture_task), \
             patch("asyncio.sleep", return_value=None):
            res = client.post("/api/installer/update", json={"version": "26.3", "build": 253})
            assert res.status_code == 200
            assert res.json()["auto_stopping"] is True

            # Before background task runs, progress must immediately report stopping + is_active=True (never idle 0%)
            prog_before = client.get("/api/installer/progress")
            assert prog_before.status_code == 200
            pb = prog_before.json()
            assert pb["status"] == "stopping"
            assert pb["percent"] == 0
            assert pb["is_active"] is True
            assert pb["is_downloading"] is False

            # Concurrent update request must fail with 409 Conflict
            dup_res = client.post("/api/installer/update", json={"version": "26.3", "build": 253})
            assert dup_res.status_code == 409

            assert len(tasks_to_run) == 1
            await tasks_to_run[0]

            # Preventive backup ran while active stage was "backing_up" (not idle)
            assert ("backup", "backing_up") == ("backup", observed_stages[0][1]["status"])
            assert ("download_kwargs", False) in observed_stages

            # Pipeline sets final completed status after save_runtime_config and auto-restart
            assert mock_dl.active_download["status"] == "completed"
            assert mock_dl.active_download["percent"] == 100

            # First /progress poll returns completed (100%), subsequent poll resets to idle (0%)
            prog_done = client.get("/api/installer/progress").json()
            assert prog_done["status"] == "completed"
            assert prog_done["percent"] == 100
            assert prog_done["is_active"] is False

            prog_reset = client.get("/api/installer/progress").json()
            assert prog_reset["status"] == "idle"
            assert prog_reset["percent"] == 0
            assert prog_reset["is_active"] is False
            assert prog_reset["is_downloading"] is False

            # Case 2: Server offline & preventive backup fails -> sets backing_up initially then error stage
            status_val = "OFFLINE"
            tasks_to_run.clear()
            mock_bm.create_backup.side_effect = None
            mock_bm.create_backup.return_value = {"status": "error", "message": "Disk full"}
            mock_dl.download_file.reset_mock()

            res2 = client.post("/api/installer/update", json={"version": "26.3", "build": 253})
            assert res2.status_code == 200
            pb2 = client.get("/api/installer/progress").json()
            assert pb2["status"] == "backing_up"
            assert pb2["is_active"] is True

            await tasks_to_run[0]
            mock_dl.download_file.assert_not_called()
            prog_err = client.get("/api/installer/progress").json()
            assert prog_err["status"] == "error: Disk full"
            assert prog_err["is_active"] is False


@pytest.mark.asyncio
async def test_download_manager_complete_on_finish_false_and_progress_active_flags(tmp_path):
    import hashlib
    import io
    import httpx
    from app.core.downloader import DownloadManager

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
        zf.writestr("payload.bin", b"A" * (600 * 1024))
    jar_bytes = buf.getvalue()
    sha256_hex = hashlib.sha256(jar_bytes).hexdigest()

    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            headers={"content-length": str(len(jar_bytes))},
            content=jar_bytes,
        )
    )
    real_async_client = httpx.AsyncClient

    dl = DownloadManager()
    with patch.object(settings, "data_dir", tmp_path), \
         patch.object(settings, "instance_dir", tmp_path), \
         patch("app.core.downloader.httpx.AsyncClient", side_effect=lambda **kw: real_async_client(transport=transport, follow_redirects=True)):
        dest = await dl.download_file(
            "https://fill-data.papermc.io/v1/objects/server.jar",
            "server.jar",
            preserve_existing_configs=True,
            verify_integrity=True,
            expected_sha256=sha256_hex,
            complete_on_finish=False,
        )

    assert dest == tmp_path / "server.jar"
    assert dest.exists()
    assert dl.active_download["status"] == "installing"
    assert dl.active_download["percent"] == 100
    assert dl.progress["is_active"] is True
    assert dl.progress["is_downloading"] is False

    # Confirm blocking pre/post statuses keep is_active=True without breaking is_downloading
    dl.active_download = {"status": "backing_up", "percent": 0}
    assert dl.progress["is_active"] is True
    assert dl.progress["is_downloading"] is False


@pytest.mark.asyncio
async def test_activity_logs_players_commands_and_errors_and_commands_endpoint(tmp_path, client, monkeypatch):
    import asyncio
    import zipfile
    from app.core.activity_manager import ActivityManager
    from app.core.process_manager import ProcessManager

    # 1. Test /api/server/commands discovery (plugins + Cobblemon mods + live online players)
    plugins_dir = tmp_path / "plugins"
    mods_dir = tmp_path / "mods"
    plugins_dir.mkdir()
    mods_dir.mkdir()

    with zipfile.ZipFile(plugins_dir / "CustomShop.jar", "w") as zf:
        zf.writestr("plugin.yml", "name: CustomShop\ncommands:\n  myshop:\n    description: Open shop\n")
    (mods_dir / "Cobblemon-fabric-1.8.4.jar").write_bytes(b"fake")

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from app.core.process_manager import process_manager as pm_proxy
    pm_target = pm_proxy._get_target()
    orig_online = set(pm_target.online_players)
    try:
        pm_target.online_players = {"Marcus", "Alex"}
        r_cmds = client.get("/api/server/commands")
        assert r_cmds.status_code == 200
        cdata = r_cmds.json()
        assert "Marcus" in cdata["online_players"]
        assert "Alex" in cdata["online_players"]
        assert "myshop" in cdata["custom_commands"]
        assert "pokegive" in cdata["custom_commands"]
    finally:
        pm_target.online_players = orig_online

    # 2. Test player join/leave, in-game command, and server error capture into ActivityManager
    am = ActivityManager(log_file=tmp_path / "act.json")
    pm = ProcessManager(instance_id="default")
    with patch("app.core.process_manager.activity_manager", am), \
         patch("app.core.player_manager.player_manager.record_connection"), \
         patch("app.core.player_manager.player_manager.record_disconnection"), \
         patch("app.core.webhook_manager.webhook_manager.dispatch"):
        await pm._handle_player_event("Marcus", joined=True)
        await pm._handle_player_event("Marcus", joined=False)

        # Feed stream with in-game command and server error lines
        stream = asyncio.StreamReader()
        stream.feed_data(
            b"[20:01:01] [Server thread/INFO]: Marcus issued server command: /gamemode creative\n"
            b"[20:01:02] [Server thread/ERROR]: Encountered an unexpected exception: NullPointerException\n"
            b"[20:01:03] [Server thread/ERROR]: Encountered an unexpected exception: NullPointerException\n"
        )
        stream.feed_eof()
        await pm._read_stream(stream)

    logs_res = am.get_logs(limit=50)
    logs = logs_res["logs"] if isinstance(logs_res, dict) else logs_res
    cats_actions = [(e["category"], e["action"], e["user"]) for e in logs]
    assert ("players", "Jugador conectado", "Marcus") in cats_actions
    assert ("players", "Jugador desconectado", "Marcus") in cats_actions
    assert ("console", "Comando in-game", "Marcus") in cats_actions
    err_entries = [e for e in logs if e["category"] == "errors"]
    # Duplicate error within 30s must be deduplicated to 1 entry
    assert len(err_entries) == 1
    assert "NullPointerException" in err_entries[0]["details"]

