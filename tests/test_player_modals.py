import asyncio
import pytest
from fastapi.testclient import TestClient
from app.main import app, get_current_user
from app.core.player_manager import player_manager
from app.core.process_manager import process_manager

@pytest.fixture
def client():
    app.dependency_overrides[get_current_user] = lambda: True
    yield TestClient(app)
    app.dependency_overrides.clear()

def test_kick_all_players_offline():
    """Verify kick-all behavior when server is offline."""
    orig_status = process_manager.get_status
    try:
        process_manager.get_status = lambda: "OFFLINE"
        process_manager.online_players.clear()
        
        res = asyncio.run(player_manager.kick_all_players("Mantenimiento programado"))
        assert res["status"] == "warning"
        assert "fuera de línea" in res["message"].lower() or "offline" in res["message"].lower()
    finally:
        process_manager.get_status = orig_status

def test_kick_all_players_online():
    """Verify kick-all sends commands and clears online players when server is running."""
    orig_status = process_manager.get_status
    orig_send = process_manager.send_command
    try:
        process_manager.get_status = lambda: "RUNNING"
        commands_sent = []
        async def mock_send(cmd):
            commands_sent.append(cmd)
            return True
        process_manager.send_command = mock_send

        process_manager.online_players.clear()
        process_manager.online_players.add("TestSteve")
        process_manager.online_players.add("TestAlex")
        
        res = asyncio.run(player_manager.kick_all_players("Reinicio de servidor por mantenimiento"))
        assert res["status"] == "success"
        assert res["count"] == 2
        assert len(process_manager.online_players) == 0
        assert any("kick TestSteve" in c or "kick @a" in c for c in commands_sent)
    finally:
        process_manager.get_status = orig_status
        process_manager.send_command = orig_send

def test_http_kick_all_endpoint(client):
    """Verify POST /api/players/kick-all endpoint."""
    orig_status = process_manager.get_status
    orig_send = process_manager.send_command
    try:
        process_manager.get_status = lambda: "RUNNING"
        process_manager.send_command = lambda cmd: asyncio.sleep(0)
        process_manager.online_players.add("Gamer123")
        
        http_res = client.post("/api/players/kick-all", json={"reason": "Mantenimiento del servidor"})
        assert http_res.status_code == 200
        data = http_res.json()
        assert data["status"] == "success"
        assert "expulsado a todos" in data["message"]
    finally:
        process_manager.get_status = orig_status
        process_manager.send_command = orig_send

def test_ban_player_offline_and_reason_reflection(client):
    """Verify offline ban persists the reason in banned-players.json."""
    orig_status = process_manager.get_status
    try:
        process_manager.get_status = lambda: "OFFLINE"
        
        ban_res = client.post("/api/players/ban", json={"player": "BadActor", "reason": "Uso de Hacks / Trampas"})
        assert ban_res.status_code == 200
        assert ban_res.json()["status"] == "success"

        # Verify banned list reflects reason
        list_res = client.get("/api/players/list")
        assert list_res.status_code == 200
        banned = list_res.json()["banned"]
        bad_actor_entry = next((b for b in banned if b["name"].lower() == "badactor"), None)
        assert bad_actor_entry is not None
        assert bad_actor_entry["reason"] == "Uso de Hacks / Trampas"

        # Clean up test ban
        pardon_res = client.post("/api/players/pardon", json={"player": "BadActor"})
        assert pardon_res.status_code == 200
    finally:
        process_manager.get_status = orig_status

def test_ban_player_online_sends_command(client):
    """Verify online ban dispatches console command with reason."""
    orig_status = process_manager.get_status
    orig_send = process_manager.send_command
    try:
        process_manager.get_status = lambda: "RUNNING"
        commands_sent = []
        async def mock_send(cmd):
            commands_sent.append(cmd)
            return True
        process_manager.send_command = mock_send

        ban_online_res = client.post("/api/players/ban", json={"player": "TrollPlayer", "reason": "Griefing masivo"})
        assert ban_online_res.status_code == 200
        assert any("ban TrollPlayer Griefing masivo" in c for c in commands_sent)
    finally:
        process_manager.get_status = orig_status
        process_manager.send_command = orig_send

import re as _re

def test_add_player_rejects_special_characters(client):
    """Invalid player names (potential XSS / command injection) are rejected."""
    res = client.post("/api/players/add", json={"player": "<script>alert(1)</script>"})
    assert res.status_code == 200
    assert res.json()["status"] == "error"

def test_offline_ban_writes_uuid_and_offset_date(client):
    """Offline bans store a real offline UUID and a date with UTC offset."""
    orig_status = process_manager.get_status
    try:
        process_manager.get_status = lambda: "OFFLINE"
        name = "BadActor_UUID"
        ban_res = client.post("/api/players/ban", json={"player": name, "reason": "test"})
        assert ban_res.status_code == 200
        assert ban_res.json()["status"] == "success"

        list_res = client.get("/api/players/list")
        banned = list_res.json()["banned"]
        entry = next((b for b in banned if b["name"].lower() == name.lower()), None)
        assert entry is not None
        assert entry["uuid"] and len(entry["uuid"]) == 36
        assert _re.search(r"[+\-]\d{4}$", (entry["created"] or "").strip())

        # Cleanup
        client.post("/api/players/pardon", json={"player": name})
    finally:
        process_manager.get_status = orig_status

def test_player_history_flush_persists(tmp_path, monkeypatch):
    """Verifies the debounced player-history writer persists entries on flush()."""
    import json
    from app.config import settings
    from app.core.player_manager import PlayerManager

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    pm = PlayerManager()
    try:
        pm.record_connection("FlushPlayer")
        pm.flush()
        assert (tmp_path / "dockraft_players.json").exists()
        hist = json.loads((tmp_path / "dockraft_players.json").read_text(encoding="utf-8"))
        assert "FlushPlayer" in hist
        assert hist["FlushPlayer"]["last_connection"]
    finally:
        pm.flush()


def test_whitelist_toggle_and_player_management_offline(client, tmp_path, monkeypatch):
    """Verify whitelist toggle, add/remove player, add-all (excluding banned), and list response offline."""
    import json
    from app.config import settings
    from app.core.database import db

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(player_manager._get_target(), "_history_file", tmp_path / "dockraft_players.json")
    monkeypatch.setitem(settings.runtime_config, "server_type", "paper")
    monkeypatch.setattr(db, "load_players", lambda _iid: {})
    monkeypatch.setattr(db, "save_players", lambda _iid, _snap: None)
    orig_status = process_manager.get_status
    orig_online = set(process_manager.online_players)
    orig_history = dict(player_manager._player_history)
    try:
        process_manager.get_status = lambda: "OFFLINE"
        process_manager.online_players.clear()
        player_manager._player_history.clear()
        (tmp_path / "server.properties").write_text("motd=Test\nwhite-list=false\n", encoding="utf-8")

        # Initially disabled
        res = client.get("/api/players/list")
        assert res.status_code == 200
        assert res.json()["whitelist_enabled"] is False

        # Enable whitelist
        tog = client.post("/api/players/whitelist/toggle", json={"enabled": True})
        assert tog.status_code == 200
        assert tog.json()["status"] == "success"
        assert tog.json()["whitelist_enabled"] is True
        assert "white-list=true" in (tmp_path / "server.properties").read_text(encoding="utf-8")

        # Add a player directly to whitelist via /api/players/add
        add_res = client.post("/api/players/add", json={"player": "AlicePlayer", "whitelist": True})
        assert add_res.status_code == 200
        assert add_res.json()["status"] == "success"
        assert add_res.json().get("whitelisted") is True

        # Add a non-whitelisted player + a banned player
        client.post("/api/players/add", json={"player": "BobPlayer"})
        client.post("/api/players/ban", json={"player": "EvilPlayer", "reason": "Grief"})

        # Bulk add existing players -> adds BobPlayer, skips EvilPlayer (banned) and AlicePlayer (already WL)
        all_res = client.post("/api/players/whitelist/add-all", json={"only_online": False})
        assert all_res.status_code == 200
        assert all_res.json()["status"] == "success"
        assert all_res.json()["added"] == 1

        wl_data = json.loads((tmp_path / "whitelist.json").read_text(encoding="utf-8"))
        wl_names = {entry["name"].lower() for entry in wl_data}
        assert "aliceplayer" in wl_names
        assert "bobplayer" in wl_names
        assert "evilplayer" not in wl_names

        # Remove AlicePlayer from whitelist
        rem_res = client.post("/api/players/whitelist/remove", json={"player": "AlicePlayer"})
        assert rem_res.status_code == 200
        assert rem_res.json()["status"] == "success"

        list_data = client.get("/api/players/list").json()
        assert list_data["whitelist_enabled"] is True
        assert list_data["whitelist_count"] == 1
        by_name = {p["name"].lower(): p for p in list_data["players"]}
        assert by_name["bobplayer"]["is_whitelisted"] is True
        assert by_name["aliceplayer"]["is_whitelisted"] is False

        # Disable whitelist
        tog_off = client.post("/api/players/whitelist/toggle", json={"enabled": False})
        assert tog_off.status_code == 200
        assert tog_off.json()["whitelist_enabled"] is False
        assert "white-list=false" in (tmp_path / "server.properties").read_text(encoding="utf-8")
    finally:
        process_manager.get_status = orig_status
        process_manager.online_players.clear()
        process_manager.online_players.update(orig_online)
        player_manager._player_history.clear()
        player_manager._player_history.update(orig_history)


def test_whitelist_online_dispatches_console_commands(client, tmp_path, monkeypatch):
    """Verify online Java server dispatches whitelist on/off/add/remove console commands."""
    from app.config import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setitem(settings.runtime_config, "server_type", "paper")
    orig_status = process_manager.get_status
    orig_send = process_manager.send_command
    try:
        process_manager.get_status = lambda: "RUNNING"
        commands_sent = []

        async def mock_send(cmd):
            commands_sent.append(cmd)
            return {"status": "success"}

        process_manager.send_command = mock_send

        r1 = client.post("/api/players/whitelist/toggle", json={"enabled": True})
        assert r1.status_code == 200 and r1.json()["status"] == "success"
        r2 = client.post("/api/players/whitelist/add", json={"player": "SteveMC"})
        assert r2.status_code == 200 and r2.json()["status"] == "success"
        r3 = client.post("/api/players/whitelist/remove", json={"player": "SteveMC"})
        assert r3.status_code == 200 and r3.json()["status"] == "success"
        r4 = client.post("/api/players/whitelist/toggle", json={"enabled": False})
        assert r4.status_code == 200 and r4.json()["status"] == "success"

        assert "whitelist on" in commands_sent
        assert "whitelist add SteveMC" in commands_sent
        assert "whitelist remove SteveMC" in commands_sent
        assert "whitelist off" in commands_sent
    finally:
        process_manager.get_status = orig_status
        process_manager.send_command = orig_send
