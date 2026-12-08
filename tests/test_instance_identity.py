from pathlib import Path
from fastapi.testclient import TestClient

from app.config import settings
from app.core.security import create_session_token
from app.main import app


def test_get_instance_label_priority(tmp_path):
    orig_inst_dir = settings.instance_dir
    orig_server_name = settings.runtime_config.get("server_name")

    try:
        # 1. Non-default server_name is used
        settings.runtime_config["server_name"] = "Survival Técnico"
        assert settings.get_instance_label() == "Survival Técnico"

        # 2. With default server_name inside desktop instancias/<slug>, folder name is used
        inst_dir = tmp_path / "instancias" / "instancia-2"
        inst_dir.mkdir(parents=True)
        settings.instance_dir = inst_dir
        settings.runtime_config["server_name"] = "Mi Servidor Dockraft"
        assert settings.get_instance_label() == "instancia-2"

        # 3. Outside instancias/ with default name falls back cleanly
        settings.instance_dir = tmp_path
        assert settings.get_instance_label() == "Mi Servidor Dockraft"
    finally:
        settings.instance_dir = orig_inst_dir
        if orig_server_name is not None:
            settings.runtime_config["server_name"] = orig_server_name


def test_login_and_dashboard_render_instance_identifier():
    from app.core.database import db

    orig_admin_pwd = settings.admin_password
    orig_server_name = settings.runtime_config.get("server_name")
    created_default = False
    try:
        settings.admin_password = "test-admin-password"
        settings.runtime_config["server_name"] = 'Instancia-<Alfa> & "2"'
        if not db.get_instance("default"):
            admin_u = db.ensure_admin_user(settings.admin_user, settings.admin_password)
            db.create_instance(
                instance_id="default",
                name='Instancia-<Alfa> & "2"',
                owner_id=admin_u["id"],
                data_dir=str(settings._default_data_dir),
                backups_dir=str(settings._default_backups_dir),
                mc_port=25565,
            )
            created_default = True

        client = TestClient(app)

        login_res = client.get("/login")
        assert login_res.status_code == 200
        assert 'id="login-instance-badge"' not in login_res.text
        assert "<title>Dockraft</title>" in login_res.text

        tok = create_session_token()
        client.cookies.set("dockraft_token", tok)

        # Hub view keeps clean Dockraft branding without leaking server name in sidebar
        hub_res = client.get("/")
        assert hub_res.status_code == 200
        assert "<title>Dockraft</title>" in hub_res.text
        assert 'id="sidebar-instance-name"' not in hub_res.text

        # Server view displays the active server name in sidebar
        srv_res = client.get("/?server=default")
        assert srv_res.status_code == 200
        assert "<title>Dockraft</title>" in srv_res.text
        assert 'id="sidebar-instance-name"' in srv_res.text

        status_res = client.get("/api/server/status")
        assert status_res.status_code == 200
        assert status_res.json()["instance_name"] == 'Instancia-<Alfa> & "2"'
    finally:
        if created_default and db.get_instance("default"):
            db.delete_instance("default")
        settings.admin_password = orig_admin_pwd
        if orig_server_name is not None:
            settings.runtime_config["server_name"] = orig_server_name


def test_docker_entrypoint_and_compose_single_container_naming():
    ep = Path("docker-entrypoint.sh")
    raw = ep.read_bytes()
    assert b"\r\n" not in raw, "docker-entrypoint.sh must use LF line endings"
    text = raw.decode("utf-8")
    assert "setpriv --reuid=" in text
    assert "PUID=1000" in text
    assert "exec \"$@\"" in text

    compose = Path("docker-compose.yml").read_text(encoding="utf-8")
    assert "container_name: dockraft" in compose
    assert "INSTANCE_NAME" not in compose
