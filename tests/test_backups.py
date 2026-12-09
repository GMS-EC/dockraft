import pytest
import zipfile
import io
from fastapi.testclient import TestClient
from app.main import app
from app.config import settings
from app.core.backup_manager import backup_manager

from app.core.security import create_session_token

client = TestClient(app)
client.cookies.set("dockraft_session", create_session_token())

def test_backup_create_list_restore_delete(tmp_path):
    # Setup a dummy server file
    dummy_file = settings.data_dir / "test_file.txt"
    dummy_file.write_text("hello minecraft world", encoding="utf-8")

    # 1. Create backup via API
    res = client.post("/api/backups/create", json={"tag": "test"})
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "success"
    filename = data["filename"]
    assert filename.endswith(".zip")
    assert data["origin"] == "manual"
    assert data["is_auto"] is False
    assert "manual" not in filename and "auto" not in filename

    # 2. List backups
    res_list = client.get("/api/backups/list")
    assert res_list.status_code == 200
    items = res_list.json()
    item = next((b for b in items if b["filename"] == filename), None)
    assert item is not None
    assert item["origin"] == "manual"
    assert item["is_auto"] is False

    # 3. Download backup
    res_dl = client.get(f"/api/backups/download/{filename}")
    assert res_dl.status_code == 200
    assert len(res_dl.content) > 0

    # 4. Modify test file and restore
    dummy_file.write_text("corrupted content", encoding="utf-8")
    res_rest = client.post("/api/backups/restore", json={"filename": filename})
    assert res_rest.status_code == 200
    assert dummy_file.read_text(encoding="utf-8") == "hello minecraft world"

    # 5. Delete backup
    res_del = client.delete(f"/api/backups/{filename}")
    assert res_del.status_code == 200
    assert res_del.json()["status"] == "deleted"

    # Clean up dummy file
    if dummy_file.exists():
        dummy_file.unlink()

def test_backup_selective_scopes_and_targets(tmp_path):
    # Setup test files and folders
    world_dir = settings.data_dir / "world"
    world_dir.mkdir(parents=True, exist_ok=True)
    (world_dir / "level.dat").write_text("level data", encoding="utf-8")
    
    plugins_dir = settings.data_dir / "plugins"
    plugins_dir.mkdir(parents=True, exist_ok=True)
    (plugins_dir / "plugin.jar").write_text("fake jar", encoding="utf-8")

    props_file = settings.data_dir / "server.properties"
    props_file.write_text("server-port=25565\n", encoding="utf-8")

    # Test GET targets
    res_targets = client.get("/api/backups/targets")
    assert res_targets.status_code == 200
    targets = res_targets.json()
    target_names = [t["name"] for t in targets]
    assert "world" in target_names
    assert "plugins" in target_names

    # Test create worlds-only backup
    res_w = client.post("/api/backups/create", json={"tag": "test", "scope": "worlds"})
    assert res_w.status_code == 200
    data_w = res_w.json()
    assert data_w["filename"].endswith(".zip")
    assert data_w["scope"] == "worlds"
    assert data_w["origin"] == "manual"

    # Test create custom backup selecting only plugins
    res_c = client.post("/api/backups/create", json={"tag": "auto", "scope": "custom", "targets": ["plugins"]})
    assert res_c.status_code == 200
    data_c = res_c.json()
    assert data_c["filename"].endswith(".zip")
    assert data_c["scope"] == "custom"
    assert data_c["origin"] == "auto"

    # Verify list reports correct scope labels and origins without embedding them in filename
    res_list = client.get("/api/backups/list")
    assert res_list.status_code == 200
    items = res_list.json()
    item_w = next((b for b in items if b["filename"] == data_w["filename"]), None)
    item_c = next((b for b in items if b["filename"] == data_c["filename"]), None)
    assert item_w is not None and item_w["scope"] == "worlds" and item_w["is_auto"] is False
    assert item_c is not None and item_c["scope"] == "custom" and item_c["is_auto"] is True

    # Clean up backups and test files
    client.delete(f"/api/backups/{data_w['filename']}")
    client.delete(f"/api/backups/{data_c['filename']}")
    if (world_dir / "level.dat").exists():
        (world_dir / "level.dat").unlink()
    try:
        if world_dir.exists():
            world_dir.rmdir()
    except OSError:
        pass
    if (plugins_dir / "plugin.jar").exists():
        (plugins_dir / "plugin.jar").unlink()
    try:
        if plugins_dir.exists():
            plugins_dir.rmdir()
    except OSError:
        pass

def test_backup_config_endpoints():
    res = client.get("/api/backups/config")
    assert res.status_code == 200
    cfg = res.json()
    assert "auto_backup" in cfg
    assert "backup_interval_hours" in cfg
    assert "backup_max_count" in cfg

    # Update config
    res_save = client.post("/api/backups/config", json={
        "auto_backup": True,
        "backup_interval_hours": 12,
        "backup_max_count": 7
    })
    assert res_save.status_code == 200
    updated = res_save.json()["config"]
    assert updated["auto_backup"] is True
    assert updated["backup_interval_hours"] == 12
    assert updated["backup_max_count"] == 7

def test_server_import_from_zip(tmp_path):
    # Build an in-memory zip representing a paper server
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w") as zf:
        zf.writestr("paper-1.21.4.jar", "fake-jar-data")
        zf.writestr("server.properties", "motd=ImportedServer\nserver-port=25565\n")
    zip_buffer.seek(0)

    res = client.post(
        "/api/server/import",
        files={"file": ("my_server.zip", zip_buffer.getvalue(), "application/zip")},
        data={"accept_eula": "true"}
    )
    assert res.status_code == 200
    resp_data = res.json()
    assert resp_data["status"] == "success"
    assert resp_data["server_type"] == "paper"

    # Clean up imported files
    jar = settings.data_dir / "paper-1.21.4.jar"
    if jar.exists():
        jar.unlink()

def test_imported_server_update_info_available():
    paper_jar = settings.data_dir / "paper-.jar"
    paper_jar.write_text("fake-paper-content", encoding="utf-8")

    settings.save_runtime_config({
        "server_type": "paper",
        "server_file": "paper-.jar",
        "server_version": "importado"
    })

    try:
        res = client.get("/api/installer/update-info")
        assert res.status_code == 200
        data = res.json()
        assert data["is_installed"] is True
        assert data["server_type"] == "paper"
        assert data["update_available"] is True
        assert len(data["versions"]) > 0
    finally:
        if paper_jar.exists():
            paper_jar.unlink()


def test_backup_background_job_and_status_polling():
    import time

    dummy_file = settings.data_dir / "bg_backup_test.txt"
    dummy_file.write_text("background backup payload", encoding="utf-8")
    created_filename = None

    try:
        with TestClient(app) as tc:
            tc.cookies.set("dockraft_session", create_session_token())
            res = tc.post("/api/backups/create", json={"tag": "bg", "background": True})
            assert res.status_code == 200
            start_data = res.json()
            assert start_data["status"] == "started"
            job_id = start_data["job_id"]
            assert job_id

            final_status = None
            for _ in range(100):
                st_res = tc.get("/api/backups/status")
                assert st_res.status_code == 200
                st = st_res.json()
                if not st.get("is_running") and st.get("job_id") == job_id:
                    final_status = st
                    break
                time.sleep(0.05)

            assert final_status is not None
            assert final_status["status"] == "completed"
            created_filename = final_status["filename"]
            assert created_filename and created_filename.endswith(".zip")
    finally:
        backup_manager.active_backup = None
        if created_filename:
            client.delete(f"/api/backups/{created_filename}")
        if dummy_file.exists():
            dummy_file.unlink()


def test_backup_rejects_concurrent_job_with_409():
    dummy_file = settings.data_dir / "conflict_backup_test.txt"
    dummy_file.write_text("conflict payload", encoding="utf-8")
    backup_manager.try_start_job("existing_job_1", stage="compressing")

    try:
        res = client.post("/api/backups/create", json={"tag": "test", "background": True})
        assert res.status_code == 409
    finally:
        backup_manager.active_backup = None
        if dummy_file.exists():
            dummy_file.unlink()


def test_backup_background_error_releases_lock_and_reports_status(monkeypatch):
    import time

    dummy_file = settings.data_dir / "err_backup_test.txt"
    dummy_file.write_text("error payload", encoding="utf-8")

    def boom(**kwargs):
        raise RuntimeError("disk full simulated")

    monkeypatch.setattr(backup_manager, "create_backup", boom)

    try:
        with TestClient(app) as tc:
            tc.cookies.set("dockraft_session", create_session_token())
            res = tc.post("/api/backups/create", json={"tag": "err", "background": True})
            assert res.status_code == 200
            job_id = res.json()["job_id"]

            final_status = None
            for _ in range(100):
                st = tc.get("/api/backups/status").json()
                if not st.get("is_running") and st.get("job_id") == job_id:
                    final_status = st
                    break
                time.sleep(0.05)

            assert final_status is not None
            assert final_status["status"] == "error"
            assert "disk full simulated" in (final_status.get("error") or "")
            assert backup_manager.progress["is_running"] is False
    finally:
        backup_manager.active_backup = None
        if dummy_file.exists():
            dummy_file.unlink()


def test_chunked_file_upload_and_cancel(tmp_path, monkeypatch):
    """Verify multi-chunk file upload reassembles atomically, hides .part files, and supports cancel cleanup."""
    from app.core.file_manager import file_manager

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "data_dir", data_dir)
    file_manager.invalidate_quota_cache()

    payload = b"0123456789ABCDEF" * 1024  # 16 KB split into 3 chunks
    c1, c2, c3 = payload[:6000], payload[6000:12000], payload[12000:]
    upload_id = "up_test_chunk_001"

    r1 = client.post(
        "/api/files/upload/chunk",
        data={"path": "", "upload_id": upload_id, "filename": "big_modpack.zip", "chunk_index": "0", "total_chunks": "3", "total_size": str(len(payload))},
        files={"file": ("big_modpack.zip", c1, "application/octet-stream")},
    )
    assert r1.status_code == 200
    assert r1.json()["status"] == "chunk_ok"

    # Temporary .part file is hidden from directory listings
    listing = client.get("/api/files/list").json()
    assert not any(".dockraft_upload_" in item["name"] for item in listing["items"])

    r2 = client.post(
        "/api/files/upload/chunk",
        data={"path": "", "upload_id": upload_id, "filename": "big_modpack.zip", "chunk_index": "1", "total_chunks": "3", "total_size": str(len(payload))},
        files={"file": ("big_modpack.zip", c2, "application/octet-stream")},
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "chunk_ok"

    r3 = client.post(
        "/api/files/upload/chunk",
        data={"path": "", "upload_id": upload_id, "filename": "big_modpack.zip", "chunk_index": "2", "total_chunks": "3", "total_size": str(len(payload))},
        files={"file": ("big_modpack.zip", c3, "application/octet-stream")},
    )
    assert r3.status_code == 200
    assert r3.json()["status"] == "uploaded"
    assert r3.json()["size"] == len(payload)
    assert (data_dir / "big_modpack.zip").read_bytes() == payload
    assert not (data_dir / f".dockraft_upload_{upload_id}.part").exists()

    # Cancel cleans up partial file
    cancel_id = "up_test_cancel_002"
    rc1 = client.post(
        "/api/files/upload/chunk",
        data={"path": "", "upload_id": cancel_id, "filename": "aborted.zip", "chunk_index": "0", "total_chunks": "2", "total_size": "2000"},
        files={"file": ("aborted.zip", b"partial-bytes", "application/octet-stream")},
    )
    assert rc1.status_code == 200
    assert (data_dir / f".dockraft_upload_{cancel_id}.part").exists()
    r_del = client.delete(f"/api/files/upload/chunk?path=&upload_id={cancel_id}")
    assert r_del.status_code == 200
    assert not (data_dir / f".dockraft_upload_{cancel_id}.part").exists()


def test_chunked_server_import_with_wrapper_folder(tmp_path, monkeypatch):
    """Verify chunked /api/server/import/chunk + /finalize extracts, flattens single wrapper folder, and detects engine."""
    import io
    import zipfile
    from app.core.file_manager import file_manager
    from app.core.process_manager import process_manager

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "data_dir", data_dir)
    file_manager.invalidate_quota_cache()
    monkeypatch.setattr(process_manager._get_target(), "get_status", lambda: "OFFLINE")

    # Build a zip whose files are wrapped inside a single subfolder (e.g. cobbleverse_backup/)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("cobbleverse_backup/fabric-server-launch.jar", b"fake-fabric-jar")
        zf.writestr("cobbleverse_backup/server.properties", "motd=Cobbleverse\nserver-port=25565\n")
        zf.writestr("cobbleverse_backup/mods/cobblemon.jar", b"fake-mod")
    zip_bytes = buf.getvalue()
    mid = len(zip_bytes) // 2
    upload_id = "imp_test_cobble_01"

    r1 = client.post(
        "/api/server/import/chunk",
        data={"upload_id": upload_id, "filename": "cobbleverse.zip", "chunk_index": "0", "total_chunks": "2", "total_size": str(len(zip_bytes)), "chunk_offset": "0"},
        files={"file": ("cobbleverse.zip", zip_bytes[:mid], "application/zip")},
    )
    assert r1.status_code == 200
    # Send chunk 1 twice with the same chunk_offset to verify idempotent retry does not corrupt the zip
    for _ in range(2):
        r2 = client.post(
            "/api/server/import/chunk",
            data={"upload_id": upload_id, "filename": "cobbleverse.zip", "chunk_index": "1", "total_chunks": "2", "total_size": str(len(zip_bytes)), "chunk_offset": str(mid)},
            files={"file": ("cobbleverse.zip", zip_bytes[mid:], "application/zip")},
        )
        assert r2.status_code == 200

    fin = client.post("/api/server/import/finalize", json={"upload_id": upload_id, "accept_eula": True, "background": True})
    assert fin.status_code == 200
    assert fin.json()["status"] == "started"

    # Poll /api/server/import/status until background extraction finishes
    import time as _time
    final_st = None
    for _ in range(100):
        st_res = client.get("/api/server/import/status")
        assert st_res.status_code == 200
        st = st_res.json()
        if not st.get("is_running") and st.get("stage") in ("completed", "error"):
            final_st = st
            break
        _time.sleep(0.05)

    assert final_st is not None
    assert final_st["stage"] == "completed", final_st
    assert final_st["server_type"] == "fabric"
    assert final_st["server_file"] == "fabric-server-launch.jar"
    assert (data_dir / "fabric-server-launch.jar").exists()
    assert (data_dir / "mods" / "cobblemon.jar").exists()
    assert (data_dir / "eula.txt").exists()
    assert not (data_dir / f".dockraft_import_{upload_id}.part").exists()


def test_import_fabric_server_jar_auto_detects_engine_version_and_java21(tmp_path, monkeypatch):
    """Importing a Fabric pack whose launcher is named server.jar (like Cobbleverse) must detect fabric, MC 1.21.1, and Java 21."""
    import io
    import json as _json
    import zipfile
    from app.core.file_manager import file_manager
    from app.core.java_manager import JavaManager
    from app.core.process_manager import process_manager

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "data_dir", data_dir)
    file_manager.invalidate_quota_cache()
    monkeypatch.setattr(process_manager._get_target(), "get_status", lambda: "OFFLINE")
    monkeypatch.setattr(JavaManager, "get_available_java_majors", classmethod(lambda cls: [17, 21, 25]))
    monkeypatch.setattr(
        JavaManager,
        "get_java_for_major",
        classmethod(lambda cls, major, exact=False: f"/opt/java/java-{major}/bin/java" if major in (17, 21, 25) else None),
    )

    launcher_buf = io.BytesIO()
    with zipfile.ZipFile(launcher_buf, "w") as jzf:
        jzf.writestr("META-INF/MANIFEST.MF", "Main-Class: net.fabricmc.installer.ServerLauncher\nImplementation-Version: 1.1.2\n")
        jzf.writestr("install.properties", "fabric-loader-version=0.19.5\ngameVersion=1.21.1\n")
        jzf.writestr("net/fabricmc/installer/ServerLauncher.class", b"fake")

    mod_buf = io.BytesIO()
    with zipfile.ZipFile(mod_buf, "w") as mzf:
        mzf.writestr(
            "fabric.mod.json",
            _json.dumps({"schemaVersion": 1, "id": "cobblemon", "version": "1.8.4+1.21.1", "depends": {"java": "21"}}),
        )

    pack_buf = io.BytesIO()
    with zipfile.ZipFile(pack_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("server.jar", launcher_buf.getvalue())
        zf.writestr("mods/cobblemon.jar", mod_buf.getvalue())
        zf.writestr("server.properties", "motd=Cobbleverse\nserver-port=25565\n")

    upload_id = "imp_cobble_java21_01"
    raw_zip = pack_buf.getvalue()
    r1 = client.post(
        "/api/server/import/chunk",
        data={"upload_id": upload_id, "filename": "cobbleverse.zip", "chunk_index": "0", "total_chunks": "1", "total_size": str(len(raw_zip)), "chunk_offset": "0"},
        files={"file": ("cobbleverse.zip", raw_zip, "application/zip")},
    )
    assert r1.status_code == 200

    fin = client.post("/api/server/import/finalize", json={"upload_id": upload_id, "accept_eula": True, "background": False})
    assert fin.status_code == 200, fin.text
    res = fin.json()
    assert res["server_type"] == "fabric"
    assert res["server_file"] == "server.jar"
    assert settings.runtime_config["server_type"] == "fabric"
    assert settings.runtime_config["server_version"] == "1.21.1"
    assert settings.runtime_config["java_path"] == "/opt/java/java-21/bin/java"


