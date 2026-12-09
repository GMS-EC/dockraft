import os
import sys
import re
import hashlib
import logging
import httpx
import asyncio
import zipfile
import time
from pathlib import Path
from typing import List, Dict, Any, Optional, Callable, Union, Set
from app.config import settings
from app.core.fs_utils import PROTECTED_INTERNAL_FILES, atomic_write_text, safe_extract_zip
from app.core.security import build_sanitized_subprocess_env
from app.core.server_properties import ensure_initial_server_properties

logger = logging.getLogger("dockraft.downloader")

class DownloadManager:
    def __init__(self):
        self.active_download: Optional[Dict[str, Any]] = None
        self._bedrock_cache: Dict[str, Dict[str, str]] = {}
        self._paper_classified_cache: Dict[str, Dict[str, Any]] = {}

    @property
    def progress(self) -> Dict[str, Any]:
        """Expose current download progress with `is_downloading` compatibility flag."""
        active = self.active_download or {}
        status = str(active.get("status", "idle"))
        active_states = {
            "preparing",
            "stopping",
            "backing_up",
            "downloading",
            "downloading_modpack",
            "installing_loader",
            "downloading_mods",
            "verifying",
            "extracting",
            "extracting_overrides",
            "installing",
            "updating",
            "restarting",
        }
        downloading_states = {
            "downloading",
            "extracting",
            "downloading_modpack",
            "downloading_mods",
            "extracting_overrides",
        }
        return {
            "status": status,
            "percent": active.get("percent", 0),
            **active,
            "is_downloading": status in downloading_states,
            "is_active": status in active_states,
        }

    async def get_paper_versions(self, project: str = "paper") -> List[str]:
        """Fetches available Minecraft versions for Paper/Folia/Velocity using PaperMC v3 API."""
        url = f"https://fill.papermc.io/v3/projects/{project}"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            versions_dict = data.get("versions", {})
            all_versions: List[str] = []
            for group, v_list in versions_dict.items():
                if isinstance(v_list, list):
                    all_versions.extend(v_list)
            return all_versions

    async def get_paper_classified_versions(self, project: str = "paper") -> Dict[str, Any]:
        """
        Fetches PaperMC project versions and accurately classifies each as 'stable' or 'preview'
        by inspecting the actual channel ('STABLE', 'ALPHA', 'BETA') of their latest builds.
        This ensures that when a new Minecraft version (e.g. 26.3) is released in alpha/experimental
        for Paper, it is NOT falsely identified as a stable update over previous stable releases.
        Caches results for 180 seconds to avoid unnecessary API requests.
        """
        cached = self._paper_classified_cache.get(project)
        now = time.time()
        if cached and (now - cached.get("timestamp", 0) < 180):
            return cached["data"]

        url = f"https://fill.papermc.io/v3/projects/{project}"
        headers = {"User-Agent": "Dockraft-Manager/1.0"}

        async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            versions_dict = data.get("versions", {})
            all_versions: List[str] = []
            for group, v_list in versions_dict.items():
                if isinstance(v_list, list):
                    all_versions.extend(v_list)

            if not all_versions:
                return {"versions": [], "latest_stable": "", "latest_preview": ""}

            experimental_versions = {}
            latest_stable = ""
            latest_preview = ""

            # Check latest build channel for the newest versions until finding the latest STABLE version
            for pv in all_versions:
                is_pre_name = ("-pre" in pv) or ("-rc" in pv)
                if is_pre_name:
                    if not latest_preview:
                        latest_preview = pv
                    continue

                # Query latest build to inspect actual release channel
                try:
                    b_resp = await client.get(f"https://fill.papermc.io/v3/projects/{project}/versions/{pv}/builds/latest")
                    if b_resp.status_code == 200:
                        b_data = b_resp.json()
                        ch = str(b_data.get("channel", "")).upper()
                        if ch in ("STABLE", "RECOMMENDED"):
                            latest_stable = pv
                            break
                        else:
                            # ALPHA, BETA, EXPERIMENTAL
                            experimental_versions[pv] = ch or "EXPERIMENTAL"
                            if not latest_preview:
                                latest_preview = pv
                    else:
                        # Defensive fallback if builds/latest fails
                        latest_stable = pv
                        break
                except Exception as e:
                    logger.warning("[Dockraft] Warning checking Paper build channel for %s: %s", pv, e)
                    latest_stable = pv
                    break

            # If no stable version found yet, fall back to first non-pre version (or first item for Velocity snapshots)
            if not latest_stable:
                for pv in all_versions:
                    if "-pre" not in pv and "-rc" not in pv:
                        latest_stable = pv
                        break
            if not latest_stable and project == "velocity" and all_versions:
                latest_stable = all_versions[0]

            # Build full version items list with accurate channel and labels
            version_items = []
            is_past_stable = False
            for pv in all_versions:
                if pv == latest_stable:
                    is_past_stable = True

                if "-rc" in pv:
                    version_items.append({"id": pv, "label": f"{pv} (Release Candidate)", "channel": "pre"})
                elif "-pre" in pv or "pre-release" in pv.lower():
                    version_items.append({"id": pv, "label": f"{pv} (Pre-Release)", "channel": "pre"})
                elif pv in experimental_versions:
                    exp_ch = experimental_versions[pv]
                    lbl = f"{pv} (Experimental / {exp_ch.capitalize()})" if exp_ch else f"{pv} (Experimental)"
                    version_items.append({"id": pv, "label": lbl, "channel": "preview"})
                elif not is_past_stable and latest_stable and pv != latest_stable:
                    # Version is newer than latest_stable but not marked pre
                    version_items.append({"id": pv, "label": f"{pv} (Experimental / Alpha)", "channel": "preview"})
                else:
                    version_items.append({"id": pv, "label": f"{pv} (Estable)", "channel": "stable"})

            result = {
                "versions": version_items,
                "latest_stable": latest_stable,
                "latest_preview": latest_preview
            }

            self._paper_classified_cache[project] = {
                "timestamp": now,
                "data": result
            }
            return result


    async def get_paper_build(self, project: str, version: str, build_id: Optional[Union[int, str]] = None) -> Dict[str, Any]:
        """Gets specific or latest build information for a Paper version using PaperMC v3 API."""
        url = f"https://fill.papermc.io/v3/projects/{project}/versions/{version}/builds"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            builds = resp.json()
            if not builds or not isinstance(builds, list):
                raise ValueError(f"No builds found for {project} {version}")

            target_build = None
            if build_id is not None:
                try:
                    bid_int = int(build_id)
                    target_build = next((b for b in builds if int(b.get("id", -1)) == bid_int), None)
                except (ValueError, TypeError):
                    target_build = None
                if not target_build:
                    raise ValueError(f"Requested build {build_id} not found for {project} {version}")

            if not target_build:
                def _build_priority(b):
                    channel = str(b.get("channel", "")).upper()
                    is_stable = channel in ("STABLE", "DEFAULT", "")
                    return (0 if is_stable else 1, -int(b.get("id") or 0))

                target_build = min(builds, key=_build_priority)

            build_num = target_build.get("id")
            downloads = target_build.get("downloads", {})
            dl_obj = downloads.get("server:default") or next(iter(downloads.values()), None)
            if not dl_obj:
                raise ValueError(f"No download object found in build {build_num} for {project} {version}")

            download_name = dl_obj.get("name", f"{project}-{version}.jar")
            download_url = dl_obj.get("url")
            sha256 = (dl_obj.get("checksums") or {}).get("sha256")
            return {
                "build": build_num,
                "file_name": download_name,
                "download_url": download_url,
                "sha256": sha256,
            }

    async def get_paper_latest_build(self, project: str, version: str) -> Dict[str, Any]:
        """Gets the latest build information for a Paper version using PaperMC v3 API.

        NOTE: The PaperMC v3 API returns builds newest-first, so the latest build is
        the first element. We defensively select the highest build id preferring
        the stable/default channel so a beta build never shadows the last stable one.
        """
        return await self.get_paper_build(project, version, None)

    async def get_paper_build_list(self, project: str, version: str, limit: int = 30) -> List[Dict[str, Any]]:
        """Gets list of available builds for a Paper version, with commit summaries."""
        url = f"https://fill.papermc.io/v3/projects/{project}/versions/{version}/builds"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                builds = resp.json()
                if not builds or not isinstance(builds, list):
                    return []
                sorted_builds = sorted(builds, key=lambda b: -int(b.get("id", 0)))[:limit]
                result = []
                for b in sorted_builds:
                    commits = b.get("commits", [])
                    summary = commits[0].get("message", "") if commits else ""
                    result.append({
                        "id": int(b.get("id", 0)),
                        "channel": b.get("channel", "STABLE"),
                        "time": b.get("time"),
                        "summary": summary
                    })
                return result
        except Exception as e:
            logger.error("[Downloader] Error fetching paper build list for %s %s: %s", project, version, e)
            return []

    async def get_purpur_versions(self) -> List[str]:
        """Fetches available versions for Purpur."""
        url = "https://api.purpurmc.org/v2/purpur"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            versions = data.get("versions", [])
            return list(reversed(versions))

    async def get_purpur_build(self, version: str, build_id: Optional[Union[int, str]] = None) -> Dict[str, Any]:
        """Gets download URL for specific or latest Purpur build."""
        if build_id is None:
            return await self.get_purpur_latest_build(version)
        download_url = f"https://api.purpurmc.org/v2/purpur/{version}/{build_id}/download"
        return {
            "build": int(build_id) if str(build_id).isdigit() else build_id,
            "file_name": f"purpur-{version}-{build_id}.jar",
            "download_url": download_url
        }

    async def get_purpur_latest_build(self, version: str) -> Dict[str, Any]:
        """Gets download URL for latest Purpur build."""
        url = f"https://api.purpurmc.org/v2/purpur/{version}"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            latest = data.get("builds", {}).get("latest")
            download_url = f"https://api.purpurmc.org/v2/purpur/{version}/{latest}/download"
            return {
                "build": latest,
                "file_name": f"purpur-{version}-{latest}.jar",
                "download_url": download_url
            }

    async def get_purpur_build_list(self, version: str, limit: int = 30) -> List[Dict[str, Any]]:
        """Gets list of available builds for Purpur."""
        url = f"https://api.purpurmc.org/v2/purpur/{version}"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                data = resp.json()
                all_builds = data.get("builds", {}).get("all", [])
                recent = list(reversed(all_builds))[:limit]
                result = []
                for b in recent:
                    bid = int(b) if str(b).isdigit() else b
                    result.append({
                        "id": bid,
                        "channel": "STABLE",
                        "time": None,
                        "summary": ""
                    })
                return result
        except Exception as e:
            logger.error("[Downloader] Error fetching purpur build list for %s: %s", version, e)
            return []

    async def get_vanilla_versions(self) -> List[Dict[str, str]]:
        """Fetches releases from Mojang Version Manifest."""
        url = "https://launchermeta.mojang.com/mc/game/version_manifest_v2.json"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            versions = data.get("versions", [])
            # Filter primarily release versions, keep snapshots accessible
            return [
                {"id": v["id"], "type": v["type"], "url": v["url"]}
                for v in versions
                if v.get("type") in ["release", "snapshot"]
            ]

    async def get_vanilla_download_info(self, version_meta_url: str) -> Dict[str, Optional[str]]:
        """Fetches the official server.jar URL and SHA-1 from Mojang version metadata."""
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(version_meta_url)
            resp.raise_for_status()
            data = resp.json()
            server_info = data.get("downloads", {}).get("server", {})
            url = server_info.get("url")
            if not url:
                raise ValueError("No server download found in version metadata")
            return {"url": url, "sha1": server_info.get("sha1")}

    async def get_vanilla_latest(self) -> Dict[str, str]:
        """Fetches latest release and snapshot version IDs from Mojang Version Manifest."""
        url = "https://launchermeta.mojang.com/mc/game/version_manifest_v2.json"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            return data.get("latest", {"release": "", "snapshot": ""})

    async def get_fabric_version_items(self) -> List[Dict[str, Any]]:
        """Fetches all game versions for Fabric including stability flag."""
        url = "https://meta.fabricmc.net/v2/versions/game"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            return [{"id": v["version"], "stable": bool(v.get("stable", False))} for v in data]

    async def get_fabric_versions(self) -> List[str]:
        """Fetches supported game versions for Fabric."""
        items = await self.get_fabric_version_items()
        # Only stable versions
        return [v["id"] for v in items if v.get("stable", True)]

    async def get_fabric_download_url(self, game_version: str, loader_version: Optional[str] = None) -> str:
        """Gets server JAR installer URL for Fabric using the requested or latest loader and installer versions."""
        resolved_loader = loader_version or "0.16.10"  # fallback
        installer_version = "1.0.1"  # fallback
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                if not loader_version:
                    loader_resp = await client.get("https://meta.fabricmc.net/v2/versions/loader")
                    loader_resp.raise_for_status()
                    loaders = loader_resp.json()
                    if loaders:
                        resolved_loader = loaders[0].get("version", resolved_loader)

                installer_resp = await client.get("https://meta.fabricmc.net/v2/versions/installer")
                installer_resp.raise_for_status()
                installers = installer_resp.json()
                if installers:
                    installer_version = installers[0].get("version", installer_version)
        except Exception as e:
            logger.warning("[Dockraft] Warning: could not fetch latest Fabric versions, using fallback. Error: %s", e)

        return f"https://meta.fabricmc.net/v2/versions/loader/{game_version}/{resolved_loader}/{installer_version}/server/jar"

    async def get_bedrock_versions(self) -> List[str]:
        """
        Dynamically fetches the latest official stable release and preview (beta) versions
        for Minecraft Bedrock Dedicated Server directly from Mojang's live services API.
        Never relies on a fixed version string.
        """
        api_url = "https://net-secondary.web.minecraft-services.net/api/v1.0/download/links"
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        stable_ver = None
        preview_ver = None
        stable_links: Dict[str, str] = {}
        preview_links: Dict[str, str] = {}

        try:
            async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
                resp = await client.get(api_url)
                resp.raise_for_status()
                data = resp.json()
                links = data.get("result", {}).get("links", [])
                
                for item in links:
                    dl_type = item.get("downloadType", "")
                    dl_url = item.get("downloadUrl", "")
                    m = re.search(r'bedrock-server-([0-9\.]+)\.zip', dl_url)
                    if not m:
                        continue
                    ver = m.group(1)

                    if dl_type == "serverBedrockLinux":
                        stable_ver = ver
                        stable_links["linux"] = dl_url
                    elif dl_type == "serverBedrockWindows":
                        stable_ver = ver
                        stable_links["win"] = dl_url
                    elif dl_type == "serverBedrockPreviewLinux":
                        preview_ver = ver
                        preview_links["linux"] = dl_url
                    elif dl_type == "serverBedrockPreviewWindows":
                        preview_ver = ver
                        preview_links["win"] = dl_url

                versions: List[str] = []
                if stable_ver:
                    lbl_stable = f"{stable_ver} (Última Versión Estable)"
                    versions.append(lbl_stable)
                    self._bedrock_cache[lbl_stable] = stable_links
                    self._bedrock_cache[stable_ver] = stable_links

                if preview_ver:
                    lbl_preview = f"{preview_ver} (Preview / Beta)"
                    versions.append(lbl_preview)
                    self._bedrock_cache[lbl_preview] = preview_links
                    self._bedrock_cache[preview_ver] = preview_links

                if versions:
                    return versions
        except Exception as e:
            logger.warning("[Downloader] Could not fetch Bedrock versions from Mojang API: %s", e)

        # If cache already has entries from a previous successful fetch, use them
        cached_labels = [k for k in self._bedrock_cache.keys() if "(" in k]
        if cached_labels:
            return cached_labels

        # Fallback if internet or Mojang service is completely unreachable
        return ["1.26.45.1 (Última Versión Estable)", "1.26.60.21 (Preview / Beta)"]

    async def get_bedrock_download_url(self, version: str = "", platform: str = "linux") -> str:
        """
        Resolves the exact official download URL for Mojang Bedrock Dedicated Server.
        Uses cached dynamic URLs from Mojang's API first, then live API, then canonical structure.
        """
        plat = "win" if platform.lower() in ["win", "windows"] else "linux"
        is_preview = "preview" in version.lower() or "beta" in version.lower()

        # 1. Exact match in cache
        if version in self._bedrock_cache:
            url = self._bedrock_cache[version].get(plat)
            if url:
                return url

        # 2. Match by preview/stable type in cache
        for k, v in self._bedrock_cache.items():
            if is_preview and ("preview" in k.lower() or "beta" in k.lower()):
                url = v.get(plat)
                if url:
                    return url
            elif not is_preview and ("preview" not in k.lower() and "beta" not in k.lower()):
                url = v.get(plat)
                if url:
                    return url

        # 3. If cache was empty, fetch versions dynamically now to populate cache
        try:
            await self.get_bedrock_versions()
            if version in self._bedrock_cache:
                url = self._bedrock_cache[version].get(plat)
                if url:
                    return url
            for k, v in self._bedrock_cache.items():
                if is_preview and ("preview" in k.lower() or "beta" in k.lower()):
                    url = v.get(plat)
                    if url:
                        return url
                elif not is_preview and ("preview" not in k.lower() and "beta" not in k.lower()):
                    url = v.get(plat)
                    if url:
                        return url
        except Exception:
            pass

        # 4. Fallback canonical URL structure
        clean_match = re.search(r'([0-9]+\.[0-9]+(?:\.[0-9]+)+)', version)
        ver_clean = clean_match.group(1) if clean_match else "1.26.45.1"
        subpath = "bin-win-preview" if (plat == "win" and is_preview) else \
                  "bin-linux-preview" if (plat == "linux" and is_preview) else \
                  "bin-win" if plat == "win" else "bin-linux"

        return f"https://www.minecraft.net/bedrockdedicatedserver/{subpath}/bedrock-server-{ver_clean}.zip"

    async def get_forge_versions(self) -> List[Dict[str, Any]]:
        """
        Fetches available Minecraft versions and their recommended/latest Forge builds from promotions_slim.json.
        Returns list of {"id": mc_version, "label": label, "mc_version": mc_ver, "forge_build": build, "is_recommended": bool}.
        """
        url = "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json"
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            promos = data.get("promos", {})

        mc_map: Dict[str, Dict[str, str]] = {}
        for key, build in promos.items():
            if "-" in key:
                mc_ver, kind = key.rsplit("-", 1)
                if mc_ver not in mc_map:
                    mc_map[mc_ver] = {}
                mc_map[mc_ver][kind] = build

        results: List[Dict[str, Any]] = []
        for mc_ver, builds in mc_map.items():
            if "recommended" in builds:
                build = builds["recommended"]
                is_rec = True
            elif "latest" in builds:
                build = builds["latest"]
                is_rec = False
            else:
                continue

            label = f"{mc_ver} (Forge {build}{' - Recomendada' if is_rec else ' - Latest'})"
            results.append({
                "id": mc_ver,
                "label": label,
                "mc_version": mc_ver,
                "forge_build": build,
                "is_recommended": is_rec
            })

        def ver_key(v_obj):
            parts = [int(p) for p in re.findall(r'\d+', v_obj["mc_version"])]
            return parts

        results.sort(key=ver_key, reverse=True)
        return results

    async def get_forge_download_url(self, mc_version: str, forge_build: Optional[str] = None) -> str:
        """Constructs official Maven installer download URL for Forge."""
        if not forge_build:
            versions = await self.get_forge_versions()
            for v in versions:
                if v["mc_version"] == mc_version:
                    forge_build = v["forge_build"]
                    break
        if not forge_build:
            raise ValueError(f"No Forge build found for Minecraft {mc_version}")

        return f"https://maven.minecraftforge.net/net/minecraftforge/forge/{mc_version}-{forge_build}/forge-{mc_version}-{forge_build}-installer.jar"

    async def install_forge_server(self, installer_path: Path, java_bin: str = "java") -> Dict[str, Any]:
        """Runs 'java -jar <installer> --installServer' inside settings.data_dir for Forge."""
        return await self._install_forge_family_server(
            installer_path, java_bin=java_bin, family_name="Forge", jar_prefix="forge-"
        )

    async def get_neoforge_versions(self) -> List[Dict[str, Any]]:
        """Fetches available Minecraft versions and latest NeoForge builds from Maven metadata."""
        url = "https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/neoforge"
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            versions = resp.json().get("versions", [])

        mc_best: Dict[str, Dict[str, Any]] = {}
        for nf_ver in versions:
            raw = str(nf_ver).strip()
            base_part, *suffix_parts = raw.split("-", 1)
            is_beta = bool(suffix_parts) or "beta" in raw.lower() or "alpha" in raw.lower()
            nums = base_part.split(".")
            if len(nums) < 3 or not (nums[0].isdigit() and nums[1].isdigit()):
                continue
            major = int(nums[0])
            minor = int(nums[1])
            if major >= 25:
                patch = int(nums[2]) if len(nums) >= 4 and nums[2].isdigit() else 0
                mc_ver = f"{major}.{minor}" if patch == 0 else f"{major}.{minor}.{patch}"
            else:
                mc_ver = f"1.{major}" if minor == 0 else f"1.{major}.{minor}"

            existing = mc_best.get(mc_ver)
            # Prefer newer versions; never overwrite a non-beta build with a beta build
            if not existing or (not is_beta) or existing.get("is_beta", False):
                mc_best[mc_ver] = {"nf_ver": raw, "is_beta": is_beta}

        results: List[Dict[str, Any]] = []
        for mc_ver, info in mc_best.items():
            nf_ver = info["nf_ver"]
            results.append({
                "id": mc_ver,
                "label": f"{mc_ver} (NeoForge {nf_ver})",
                "mc_version": mc_ver,
                "neoforge_version": nf_ver,
                "is_recommended": not info["is_beta"],
            })

        results.sort(key=lambda item: [int(p) for p in re.findall(r"\d+", item["mc_version"])], reverse=True)
        return results

    async def get_neoforge_download_url(self, mc_version: str, neoforge_version: Optional[str] = None) -> str:
        """Constructs official Maven installer download URL for NeoForge."""
        nf_ver = (neoforge_version or "").strip()
        if not nf_ver:
            versions = await self.get_neoforge_versions()
            for v in versions:
                if v["mc_version"] == mc_version:
                    nf_ver = v["neoforge_version"]
                    break
        if not nf_ver:
            raise ValueError(f"No NeoForge build found for Minecraft {mc_version}")
        return f"https://maven.neoforged.net/releases/net/neoforged/neoforge/{nf_ver}/neoforge-{nf_ver}-installer.jar"

    async def install_neoforge_server(self, installer_path: Path, java_bin: str = "java") -> Dict[str, Any]:
        """Runs 'java -jar <installer> --installServer' inside settings.data_dir for NeoForge."""
        return await self._install_forge_family_server(
            installer_path, java_bin=java_bin, family_name="NeoForge", jar_prefix="neoforge-"
        )

    async def get_quilt_versions(self) -> List[str]:
        """Fetches stable supported Minecraft game versions for Quilt."""
        url = "https://meta.quiltmc.org/v3/versions/game"
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
        return [str(v["version"]) for v in data if v.get("stable", True) and v.get("version")]

    async def get_quilt_installer_info(self) -> Dict[str, Any]:
        """Fetches the latest official Quilt server installer metadata."""
        url = "https://meta.quiltmc.org/v3/versions/installer"
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            items = resp.json()
        if not items or not isinstance(items, list):
            raise ValueError("No Quilt installer versions available")
        top = items[0]
        hashes = top.get("hashes") or {}
        return {
            "version": top.get("version"),
            "url": top.get("url"),
            "sha256": hashes.get("sha256"),
        }

    async def install_quilt_server(
        self,
        installer_path: Path,
        mc_version: str,
        loader_version: Optional[str] = None,
        java_bin: str = "java",
    ) -> Dict[str, Any]:
        """Runs official Quilt server installer inside settings.data_dir."""
        extra_kw = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
        cmd = [java_bin, "-jar", str(installer_path), "install", "server", mc_version]
        if loader_version:
            cmd.append(loader_version)
        cmd.extend(["--download-server", "--install-dir=."])

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(settings.data_dir),
            env=build_sanitized_subprocess_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **extra_kw,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            err_msg = (stderr or stdout).decode("utf-8", errors="replace")
            raise RuntimeError(f"Quilt install server failed: {err_msg[:300]}")

        try:
            installer_path.unlink(missing_ok=True)
        except OSError:
            pass

        launch_jar = settings.data_dir / "quilt-server-launch.jar"
        if launch_jar.exists():
            return {"server_file": "quilt-server-launch.jar", "is_script": False}
        return {"server_file": "server.jar", "is_script": False}

    async def _install_forge_family_server(
        self,
        installer_path: Path,
        java_bin: str = "java",
        family_name: str = "Forge",
        jar_prefix: str = "forge-",
    ) -> Dict[str, Any]:
        """Shared '--installServer' runner for Forge and NeoForge installers inside settings.data_dir."""
        extra_kw = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
        proc = await asyncio.create_subprocess_exec(
            java_bin, "-jar", str(installer_path), "--installServer",
            cwd=str(settings.data_dir),
            env=build_sanitized_subprocess_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **extra_kw,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            err_msg = (stderr or stdout).decode("utf-8", errors="replace")
            raise RuntimeError(f"{family_name} --installServer failed: {err_msg[:300]}")

        for cleanup_path in (installer_path, installer_path.with_name(f"{installer_path.name}.log")):
            try:
                cleanup_path.unlink(missing_ok=True)
            except OSError:
                pass

        # Detect generated launch script or jar
        run_bat = settings.data_dir / "run.bat"
        run_sh = settings.data_dir / "run.sh"
        if run_bat.exists():
            try:
                bat_txt = run_bat.read_text(encoding="utf-8", errors="replace")
                cleaned_bat = re.sub(r"(?im)^\s*pause\b.*$", "", bat_txt)
                if cleaned_bat != bat_txt:
                    atomic_write_text(run_bat, cleaned_bat)
            except Exception:
                pass
        if sys.platform == "win32" and run_bat.exists():
            return {"server_file": "run.bat", "is_script": True}
        if run_sh.exists():
            if sys.platform != "win32":
                try:
                    os.chmod(run_sh, 0o755)
                except Exception:
                    pass
            return {"server_file": "run.sh", "is_script": True}

        # Legacy Forge jar check
        for f in settings.data_dir.iterdir():
            if f.is_file() and f.name.startswith(jar_prefix) and f.name.endswith(".jar") and not f.name.endswith("-installer.jar"):
                return {"server_file": f.name, "is_script": False}

        return {"server_file": "run.sh" if run_sh.exists() else "server.jar", "is_script": run_sh.exists()}

    def verify_file_integrity(
        self, file_path: Any, expected_type: str = "jar", min_size: Optional[int] = None
    ) -> bool:
        """
        Validates downloaded archive/binary to guarantee zero corruptions before replacement.
        Checks:
        1. File existence and non-zero size (at least 64 KB by default so compact bootstraps like Fabric pass).
        2. Binary magic headers (ZIP/JAR starts with PK\x03\x04).
        3. Comprehensive CRC32 check on all members via zipfile.ZipFile.testzip().
        Raises ValueError with descriptive reason if corrupt. Returns True if valid.
        """
        if isinstance(file_path, str):
            file_path = Path(file_path)

        if not file_path.exists():
            raise ValueError(f"El archivo descargado no existe en {file_path}")

        file_size = file_path.stat().st_size
        resolved_min = min_size if min_size is not None else (64 * 1024)  # At least 64 KB

        if file_size < resolved_min:
            raise ValueError(
                f"El archivo descargado está incompleto o truncado (tamaño: {file_size} bytes, mínimo: {resolved_min} bytes)"
            )

        ext = file_path.suffix.lower()
        if expected_type in ["jar", "zip"] or ext in [".jar", ".zip"]:
            # Check magic bytes
            with open(file_path, "rb") as f:
                header = f.read(4)
                if not header.startswith(b"PK\x03\x04"):
                    raise ValueError("El archivo descargado no tiene una cabecera ZIP/JAR válida (posible error 404/500 o descarga interrumpida)")

            # Check full internal zip integrity with CRC32 test
            try:
                with zipfile.ZipFile(file_path, "r") as zf:
                    corrupt_entry = zf.testzip()
                    if corrupt_entry is not None:
                        raise ValueError(
                            f"Se detectó corrupción de datos en el archivo descargado (suma CRC32 inválida en '{corrupt_entry}')"
                        )
                    namelist = zf.namelist()
                    if not namelist:
                        raise ValueError("El archivo descargado está vacío sin contenido interno")
            except zipfile.BadZipFile as bz:
                raise ValueError(f"Archivo ZIP/JAR corrupto o dañado: {str(bz)}")

        return True

    async def download_file(
        self,
        url: str,
        target_filename: str,
        is_zip: bool = False,
        preserve_existing_configs: bool = False,
        headers: Optional[Dict[str, str]] = None,
        progress_callback: Optional[Callable[[int, int], None]] = None,
        verify_integrity: bool = True,
        expected_sha256: Optional[str] = None,
        expected_sha1: Optional[str] = None,
        allowed_hosts: Optional[Set[str]] = None,
        complete_on_finish: bool = True,
    ) -> Path:
        """
        Streams download to target path with progress tracking, domain/redirect validation,
        cryptographic hash verification, and anti-corruption verification.
        """
        dest_path = settings.data_dir / target_filename
        temp_download_path = settings.data_dir / f".{target_filename}.download.tmp"
        self.active_download = {
            "file": target_filename,
            "total": 0,
            "downloaded": 0,
            "percent": 0,
            "status": "downloading"
        }

        default_headers = {"User-Agent": "Dockraft-Manager/1.0"}
        if headers:
            default_headers.update(headers)

        def _is_host_allowed(host: str) -> bool:
            if not allowed_hosts:
                return True
            h = (host or "").lower()
            return any(h == dom or h.endswith("." + dom) for dom in allowed_hosts)

        try:
            sha256_hasher = hashlib.sha256() if expected_sha256 else None
            sha1_hasher = hashlib.sha1() if expected_sha1 else None
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=True, headers=default_headers) as client:
                async with client.stream("GET", url) as response:
                    response.raise_for_status()
                    final_host = (response.url.host or "").lower()
                    if allowed_hosts and (response.url.scheme != "https" or not _is_host_allowed(final_host)):
                        raise ValueError(f"Download redirected to unexpected host: {response.url}")
                    total_size = int(response.headers.get("content-length", 0))
                    self.active_download["total"] = total_size
                    downloaded = 0

                    with open(temp_download_path, "wb") as f:
                        async for chunk in response.aiter_bytes(chunk_size=65536):
                            f.write(chunk)
                            if sha256_hasher:
                                sha256_hasher.update(chunk)
                            if sha1_hasher:
                                sha1_hasher.update(chunk)
                            downloaded += len(chunk)
                            self.active_download["downloaded"] = downloaded
                            if total_size > 0:
                                pct = int((downloaded / total_size) * 100)
                                self.active_download["percent"] = pct
                            if progress_callback:
                                progress_callback(downloaded, total_size)

            if expected_sha256 or expected_sha1 or verify_integrity:
                self.active_download["status"] = "verifying"

            if expected_sha256 and sha256_hasher:
                actual_256 = sha256_hasher.hexdigest().lower()
                if actual_256 != expected_sha256.strip().lower():
                    raise ValueError(f"SHA-256 checksum mismatch for {target_filename}")
            if expected_sha1 and sha1_hasher:
                actual_1 = sha1_hasher.hexdigest().lower()
                if actual_1 != expected_sha1.strip().lower():
                    raise ValueError(f"SHA-1 checksum mismatch for {target_filename}")

            if verify_integrity:
                await asyncio.to_thread(
                    self.verify_file_integrity,
                    temp_download_path,
                    "zip" if (is_zip or target_filename.endswith(".zip")) else "jar",
                )

            # If it's a zip (Bedrock or modpack), extract it
            if is_zip or target_filename.endswith(".zip"):
                self.active_download["status"] = "extracting"
                protected_files = {"server.properties", "permissions.json", "allowlist.json", "whitelist.json"}

                def _skip_download_member(member: zipfile.ZipInfo) -> bool:
                    parts = Path(member.filename).parts
                    if len(parts) == 1 and parts[0].lower() in PROTECTED_INTERNAL_FILES:
                        return True
                    if preserve_existing_configs:
                        target_file = settings.data_dir / member.filename
                        if target_file.exists() and member.filename.lower() in protected_files:
                            return True
                        if target_file.exists() and member.filename.startswith("worlds/"):
                            return True
                    return False

                await asyncio.to_thread(
                    safe_extract_zip,
                    temp_download_path,
                    settings.data_dir,
                    skip_member_fn=_skip_download_member,
                )

                # Ensure bedrock binary has execute permission on Unix
                bedrock_bin = settings.data_dir / "bedrock_server"
                if bedrock_bin.exists():
                    try:
                        os.chmod(bedrock_bin, 0o755)
                    except Exception:
                        pass

                # Clean up temporary zip
                if temp_download_path.exists():
                    try:
                        temp_download_path.unlink()
                    except Exception:
                        pass
            else:
                # Atomically replace destination jar/file only AFTER download & verification succeed
                if dest_path.exists():
                    try:
                        dest_path.unlink()
                    except Exception:
                        pass
                temp_download_path.replace(dest_path)

            # Auto accept EULA (not used by Velocity) and guarantee initial config before signaling completion
            s_type = str(settings.runtime_config.get("server_type") or "").strip().lower()
            if s_type != "velocity":
                self.accept_eula()
            self.ensure_initial_config(sync_initial_defaults=not preserve_existing_configs)

            self.active_download["percent"] = 100
            self.active_download["status"] = "completed" if complete_on_finish else "installing"
            return dest_path

        except Exception as e:
            if temp_download_path.exists():
                try:
                    temp_download_path.unlink()
                except Exception:
                    pass
            if self.active_download:
                self.active_download["status"] = f"error: {str(e)}"
            raise e

    @staticmethod
    def accept_eula() -> None:
        """Writes eula=true to eula.txt in the data directory."""
        eula_path = settings.data_dir / "eula.txt"
        try:
            atomic_write_text(eula_path, "# Generated by Dockraft\neula=true\n")
        except Exception:
            pass

    @staticmethod
    def ensure_initial_config(sync_initial_defaults: bool = False) -> None:
        """Ensures server.properties exists and aligns port and default allow-list/whitelist settings."""
        cfg = settings.runtime_config
        s_type = cfg.get("server_type", "paper")
        s_name = cfg.get("server_name", "Mi Servidor Dockraft")
        ensure_initial_server_properties(
            settings.data_dir,
            server_type=s_type,
            server_name=s_name,
            instance_dir=settings.instance_dir,
            sync_initial_defaults=sync_initial_defaults,
        )

    def detect_server_version(self, data_dir: Optional[Path] = None, server_file: Optional[str] = None) -> Optional[str]:
        """
        Attempts to detect the Minecraft server version from local files:
        1. version_history.json (Paper / Purpur)
        2. logs/latest.log (Server startup line)
        3. Jar file name matching regex
        4. Jar manifest / version.json inside archive
        """
        dir_path = data_dir or settings.data_dir
        if not dir_path.exists():
            return None

        # 1. Check version_history.json (Standard in Paper/Purpur)
        vh = dir_path / "version_history.json"
        if vh.exists():
            try:
                content = vh.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'MC:\s*([0-9]+\.[0-9]+(?:\.[0-9]+)?)', content)
                if m:
                    return m.group(1)
                m2 = re.search(r'([0-9]+\.[0-9]+(?:\.[0-9]+)?)', content)
                if m2:
                    return m2.group(1)
            except Exception:
                pass

        # 2. Check logs/latest.log if exists
        latest_log = dir_path / "logs" / "latest.log"
        if latest_log.exists():
            try:
                with open(latest_log, "r", encoding="utf-8", errors="ignore") as lf:
                    for _ in range(120):
                        line = lf.readline()
                        if not line:
                            break
                        m = re.search(r'(?:Starting minecraft server version|Loading Minecraft)\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)', line, re.IGNORECASE)
                        if m:
                            return m.group(1)
                        m2 = re.search(r'\(MC:\s*([0-9]+\.[0-9]+(?:\.[0-9]+)?)\)', line)
                        if m2:
                            return m2.group(1)
            except Exception:
                pass

        # 2b. Check Fabric/Vanilla bundler directories (.fabric/remappedJars & versions/<mc_ver>)
        for sub_rel in (".fabric/remappedJars", "versions"):
            sub_dir = dir_path / sub_rel
            if sub_dir.is_dir():
                try:
                    for entry in sorted(sub_dir.iterdir(), reverse=True):
                        m_ver = re.search(r'(?:^|minecraft-)([0-9]+\.[0-9]+(?:\.[0-9]+)?)', entry.name)
                        if m_ver:
                            return m_ver.group(1)
                except Exception:
                    pass

        # 3. Check candidate jar files
        candidates = []
        if server_file and (dir_path / server_file).exists():
            candidates.append(dir_path / server_file)

        try:
            for f in dir_path.iterdir():
                if f.is_file() and f.suffix == ".jar" and f not in candidates:
                    candidates.append(f)
        except Exception:
            pass

        for jar_path in candidates:
            # Check filename regex first (e.g. paper-1.20.4-398.jar)
            fn_m = re.search(r'([0-9]+\.[0-9]+(?:\.[0-9]+)?)', jar_path.name)
            if fn_m:
                return fn_m.group(1)

            # Check inside jar archive
            try:
                with zipfile.ZipFile(jar_path, 'r') as zf:
                    names = set(zf.namelist())
                    # Check install.properties (Fabric Server Launcher stores gameVersion=1.21.1)
                    if "install.properties" in names:
                        inst_props = zf.read("install.properties").decode("utf-8", errors="ignore")
                        m_gv = re.search(r'gameVersion\s*=\s*([0-9]+\.[0-9]+(?:\.[0-9]+)?)', inst_props)
                        if m_gv:
                            return m_gv.group(1)

                    # Check version.json (Mojang Vanilla / Fabric)
                    if "version.json" in names:
                        import json
                        v_data = json.loads(zf.read("version.json").decode("utf-8", errors="ignore"))
                        if "id" in v_data:
                            vid = str(v_data["id"]).strip()
                            if re.fullmatch(r'[0-9A-Za-z.\-_]{1,32}', vid):
                                return vid

                    # Check META-INF/MANIFEST.MF (skip Fabric installer launcher whose version is 1.x.x, not MC)
                    if "META-INF/MANIFEST.MF" in names:
                        mf = zf.read("META-INF/MANIFEST.MF").decode("utf-8", errors="ignore")
                        if "net.fabricmc.installer.ServerLauncher" not in mf:
                            m = re.search(r'Specification-Version:\s*([0-9]+\.[0-9]+(?:\.[0-9]+)?)', mf)
                            if m:
                                return m.group(1)
                            m2 = re.search(r'Implementation-Version:\s*.*?([0-9]+\.[0-9]+(?:\.[0-9]+)?)', mf)
                            if m2:
                                return m2.group(1)
            except Exception:
                pass

        return None

    def detect_server_build(self, data_dir: Optional[Path] = None, server_file: Optional[str] = None) -> Optional[int]:
        """
        Attempts to detect the Minecraft server build number for Paper/Purpur/Folia/Velocity:
        1. version_history.json (git-Paper-186)
        2. logs/latest.log (Paper 26.3-186 or .build.186)
        3. Jar filename (e.g. paper-26.3-186.jar)
        4. Jar manifest inside archive (Build-Number / Implementation-Version)
        """
        dir_path = data_dir or settings.data_dir
        if not dir_path.exists():
            return None

        # 1. Check version_history.json
        vh = dir_path / "version_history.json"
        if vh.exists():
            try:
                content = vh.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'git-(?:Paper|Purpur|Folia|Velocity)-([0-9]+)', content, re.IGNORECASE)
                if m:
                    return int(m.group(1))
                m2 = re.search(r'"version":\s*"([0-9]+)"', content)
                if m2:
                    return int(m2.group(1))
            except Exception:
                pass

        # 2. Check logs/latest.log
        latest_log = dir_path / "logs" / "latest.log"
        if latest_log.exists():
            try:
                with open(latest_log, "r", encoding="utf-8", errors="ignore") as lf:
                    for _ in range(150):
                        line = lf.readline()
                        if not line:
                            break
                        # Paper 26.3-186-main
                        m = re.search(r'(?:Paper|Purpur|Folia|Velocity)\s+[0-9.]+-([0-9]+)', line, re.IGNORECASE)
                        if m:
                            return int(m.group(1))
                        # Implementing API version 26.3.build.186-stable
                        m2 = re.search(r'\.build\.([0-9]+)', line, re.IGNORECASE)
                        if m2:
                            return int(m2.group(1))
                        # git-Paper-186
                        m3 = re.search(r'git-(?:Paper|Purpur|Folia|Velocity)-([0-9]+)', line, re.IGNORECASE)
                        if m3:
                            return int(m3.group(1))
            except Exception:
                pass

        # 3. Check candidate jar files
        candidates = []
        if server_file and (dir_path / server_file).exists():
            candidates.append(dir_path / server_file)

        try:
            for f in dir_path.iterdir():
                if f.is_file() and f.suffix == ".jar" and f not in candidates:
                    candidates.append(f)
        except Exception:
            pass

        for jar_path in candidates:
            # Check filename regex (e.g. paper-26.3-186.jar or purpur-1.20.4-2150.jar)
            fn_m = re.search(r'(?:paper|purpur|folia|velocity)-[0-9.]+-([0-9]+)\.jar', jar_path.name, re.IGNORECASE)
            if fn_m:
                return int(fn_m.group(1))

            # Check inside jar archive
            try:
                with zipfile.ZipFile(jar_path, 'r') as zf:
                    if "META-INF/MANIFEST.MF" in zf.namelist():
                        mf = zf.read("META-INF/MANIFEST.MF").decode("utf-8", errors="ignore")
                        m = re.search(r'Build-Number:\s*([0-9]+)', mf)
                        if m:
                            return int(m.group(1))
                        m2 = re.search(r'Implementation-Version:\s*.*?-([0-9]+)', mf)
                        if m2:
                            return int(m2.group(1))
            except Exception:
                pass

        return None

from app.core.instance_context import ScopedManagerProxy

downloader = ScopedManagerProxy("downloader")
verify_file_integrity = downloader.verify_file_integrity
