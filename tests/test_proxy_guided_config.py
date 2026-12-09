"""Tests for Velocity <-> Hub Servers Link Wizard and Guided Config Editor (velocity.toml, paper-global.yml, spigot.yml)."""
from pathlib import Path
import yaml
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.config import settings
from app.core.database import db
from app.core.instance_registry import instance_registry


@pytest.fixture
def proxy_env(tmp_path: Path):
    orig_db = db.db_path
    orig_multi = settings.multi_user
    orig_inst = settings.instances_dir
    orig_pwd = settings.admin_password
    try:
        db.rebind(tmp_path / "proxy_guided.db")
        settings.multi_user = False
        settings.instances_dir = tmp_path / "instances"
        settings.admin_password = "ProxySecretPassword123!"
        db.bootstrap_and_migrate(settings)
        instance_registry.ensure_all_loaded()
        yield tmp_path
    finally:
        settings.multi_user = orig_multi
        settings.instances_dir = orig_inst
        settings.admin_password = orig_pwd
        db.rebind(orig_db)


def test_velocity_link_wizard_and_guided_config_editors(proxy_env: Path):
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"username": "admin", "password": "ProxySecretPassword123!"}).status_code == 200

        # Create a Velocity proxy instance and a Paper backend instance
        r_vel = client.post("/api/admin/instances", json={"name": "Proxy Main", "mc_port": 25577})
        assert r_vel.status_code == 201
        vel_id = r_vel.json()["instance"]["id"]
        vel_dir = Path(db.get_instance(vel_id)["data_dir"])
        vel_hdr = {"X-Dockraft-Instance": vel_id}
        db.update_instance(vel_id, runtime_config={"server_type": "velocity", "server_file": "velocity.jar"})
        instance_registry.get(vel_id).runtime_config["server_type"] = "velocity"

        r_pap = client.post("/api/admin/instances", json={"name": "Survival Lobby", "mc_port": 25566})
        assert r_pap.status_code == 201
        pap_id = r_pap.json()["instance"]["id"]
        pap_dir = Path(db.get_instance(pap_id)["data_dir"])
        pap_hdr = {"X-Dockraft-Instance": pap_id}
        db.update_instance(pap_id, runtime_config={"server_type": "paper", "server_file": "server.jar"})
        instance_registry.get(pap_id).runtime_config["server_type"] = "paper"
        (pap_dir / "server.properties").write_text("server-port=25566\nonline-mode=true\n", encoding="utf-8")

        # 1. Inspect Velocity instance guided-config
        r_gc = client.get("/api/server/guided-config", headers=vel_hdr)
        assert r_gc.status_code == 200
        gc = r_gc.json()
        assert gc["is_velocity"] is True
        assert any(it["id"] == pap_id for it in gc["linkable_instances"])

        # 2. Link Velocity -> Paper backend in 1 click (modern mode)
        r_link = client.post(
            "/api/server/velocity/link",
            headers=vel_hdr,
            json={
                "backends": [{"instance_id": pap_id, "alias": "lobby"}],
                "forwarding_mode": "modern",
                "regenerate_secret": True,
            },
        )
        assert r_link.status_code == 200
        link_data = r_link.json()
        assert link_data["forwarding_mode"] == "modern"
        assert len(link_data["linked"]) == 1
        assert link_data["linked"][0]["alias"] == "lobby"

        # Verify files written on both sides
        secret = (vel_dir / "forwarding.secret").read_text(encoding="utf-8").strip()
        assert len(secret) >= 20
        vtoml = (vel_dir / "velocity.toml").read_text(encoding="utf-8")
        assert 'player-info-forwarding-mode = "modern"' in vtoml
        assert 'lobby = "127.0.0.1:25566"' in vtoml
        assert 'try = ["lobby"]' in vtoml

        props_txt = (pap_dir / "server.properties").read_text(encoding="utf-8")
        assert "online-mode=false" in props_txt
        pg_yaml = yaml.safe_load((pap_dir / "config" / "paper-global.yml").read_text(encoding="utf-8"))
        assert pg_yaml["proxies"]["velocity"]["enabled"] is True
        assert pg_yaml["proxies"]["velocity"]["online-mode"] is True
        assert pg_yaml["proxies"]["velocity"]["secret"] == secret

        # 3. Save guided Velocity settings
        r_vsave = client.put(
            "/api/server/guided-config",
            headers=vel_hdr,
            json={
                "velocity": {
                    "motd": "&aMi Red Dockraft",
                    "show_max_players": 250,
                    "online_mode": False,
                    "compression_threshold": 512,
                }
            },
        )
        assert r_vsave.status_code == 200
        vs = r_vsave.json()["velocity"]
        assert vs["motd"] == "&aMi Red Dockraft"
        assert vs["show_max_players"] == 250
        assert vs["online_mode"] is False
        assert vs["compression_threshold"] == 512

        # 4. Save guided paper-global.yml + spigot.yml on Paper backend
        r_psave = client.put(
            "/api/server/guided-config",
            headers=pap_hdr,
            json={
                "paper_global": {"allow_piston_duplication": True},
                "spigot": {"bungeecord": False, "mob_spawn_range": 6, "merge_radius_item": 4.0},
            },
        )
        assert r_psave.status_code == 200
        assert r_psave.json()["paper_global"]["allow_piston_duplication"] is True
        assert r_psave.json()["spigot"]["mob_spawn_range"] == 6
        assert r_psave.json()["spigot"]["merge_radius_item"] == 4.0

        sp_yaml = yaml.safe_load((pap_dir / "spigot.yml").read_text(encoding="utf-8"))
        assert sp_yaml["world-settings"]["default"]["mob-spawn-range"] == 6
        assert sp_yaml["world-settings"]["default"]["merge-radius"]["item"] == 4.0

        # 5. Fabric/Vanilla servers must NOT report is_velocity or is_paper_family
        r_fab = client.post("/api/admin/instances", json={"name": "FabricPack", "mc_port": 25568})
        assert r_fab.status_code == 201
        fab_id = r_fab.json()["instance"]["id"]
        db.update_instance(fab_id, runtime_config={"server_type": "fabric", "server_file": "server.jar"})
        instance_registry.get(fab_id).runtime_config["server_type"] = "fabric"
        r_fab_gc = client.get("/api/server/guided-config", headers={"X-Dockraft-Instance": fab_id})
        assert r_fab_gc.status_code == 200
        fab_gc = r_fab_gc.json()
        assert fab_gc["is_velocity"] is False
        assert fab_gc["is_paper_family"] is False
        assert fab_gc["velocity"] is None
        assert fab_gc["paper_global"] is None
        assert fab_gc["spigot"] is None
