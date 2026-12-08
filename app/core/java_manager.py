import os
import sys
import shutil
import logging
import subprocess
import re
from pathlib import Path
from typing import List, Dict, Any, Optional
from app.core.security import build_sanitized_subprocess_env

logger = logging.getLogger("dockraft.java")

class JavaManager:
    @staticmethod
    def get_java_version(binary_path: str) -> Optional[int]:
        """Runs '<binary> -version' and extracts the major version (8, 11, 17, 21)."""
        try:
            extra_kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)} if sys.platform == "win32" else {}
            res = subprocess.run(
                [binary_path, "-version"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=3,
                env=build_sanitized_subprocess_env(),
                **extra_kw,
            )
            output = res.stderr or res.stdout
            # Match 1.8.0_xxx or 11.0.x or 17.0.x or 21.0.x
            match = re.search(r'version "(1\.)?(\d+)', output)
            if match:
                major = int(match.group(2))
                return major
        except Exception as e:
            logger.debug("Could not detect Java version for '%s': %s", binary_path, e)
        return None

    @classmethod
    def detect_runtimes(cls) -> List[Dict[str, Any]]:
        """Finds all available Java runtimes on the machine."""
        found: List[Dict[str, Any]] = []
        checked_paths = set()

        # 1. Check default 'java' in PATH
        default_java = shutil.which("java")
        if default_java:
            v = cls.get_java_version(default_java)
            checked_paths.add(os.path.normpath(default_java).lower())
            found.append({
                "name": f"Java {v or 'Default'} (PATH)",
                "path": default_java,
                "version": v,
                "is_default": True
            })

        # 2. Check common Linux JVM directories
        linux_jvm_dirs = [
            Path("/usr/lib/jvm"),
            Path("/usr/java"),
            Path("/opt/java"),
            Path("/docker-java-home"),
            Path.home() / ".jdks",
            Path.home() / ".sdkman" / "candidates" / "java",
        ]
        for base in linux_jvm_dirs:
            if base.exists() and base.is_dir():
                for sub in base.iterdir():
                    bin_candidate = sub / "bin" / "java"
                    if bin_candidate.is_file() and os.access(bin_candidate, os.X_OK):
                        norm = str(bin_candidate.resolve()).lower()
                        if norm not in checked_paths:
                            checked_paths.add(norm)
                            v = cls.get_java_version(str(bin_candidate))
                            found.append({
                                "name": f"Java {v or sub.name} ({sub.name})",
                                "path": str(bin_candidate),
                                "version": v,
                                "is_default": False
                            })

        # 3. Check Windows Program Files directories
        win_dirs = [
            Path(r"C:\Program Files\Java"),
            Path(r"C:\Program Files\Eclipse Adoptium"),
            Path(r"C:\Program Files\Microsoft"),
            Path(r"C:\Program Files\BellSoft"),
            Path(r"C:\Program Files\Zulu"),
            Path.home() / ".jdks",
        ]
        local_app_data = os.getenv("LOCALAPPDATA")
        if local_app_data:
            win_dirs.append(Path(local_app_data) / "Programs" / "Eclipse Adoptium")
        for base in win_dirs:
            if base.exists() and base.is_dir():
                for sub in base.iterdir():
                    bin_candidate = sub / "bin" / "java.exe"
                    if bin_candidate.is_file():
                        norm = str(bin_candidate.resolve()).lower()
                        if norm not in checked_paths:
                            checked_paths.add(norm)
                            v = cls.get_java_version(str(bin_candidate))
                            found.append({
                                "name": f"Java {v or sub.name} ({sub.name})",
                                "path": str(bin_candidate),
                                "version": v,
                                "is_default": False
                            })

        return found

    @staticmethod
    def get_recommended_java(minecraft_version: str) -> int:
        """Returns the recommended Java major version for a given Minecraft version."""
        try:
            parts = [int(p) for p in re.findall(r'\d+', minecraft_version)]
            if len(parts) >= 1:
                major = parts[0]
                minor = parts[1] if len(parts) > 1 else 0
                patch = parts[2] if len(parts) > 2 else 0

                if major >= 25 or (major == 1 and minor >= 25):
                    return 25
                elif major == 3:
                    # Velocity 3.x requires Java 17+, Java 21 LTS recommended
                    return 21
                elif major == 1:
                    if minor < 17:
                        return 8
                    elif minor < 20 or (minor == 20 and patch <= 4):
                        return 17
                    elif minor <= 24:
                        return 21
                    else:
                        return 25
        except Exception:
            pass
        return 25

    @classmethod
    def _collect_available_runtimes(cls) -> List[tuple[int, str]]:
        """Collects (major_version, binary_path) pairs for all installed Java runtimes."""
        candidates = {
            17: Path("/opt/java/java-17/bin/java"),
            21: Path("/opt/java/java-21/bin/java"),
            25: Path("/opt/java/java-25/bin/java"),
        }
        available: List[tuple[int, str]] = []
        seen_paths: set = set()
        for ver in sorted(candidates.keys()):
            p = candidates[ver]
            if p.exists():
                available.append((ver, str(p)))
                seen_paths.add(str(p.resolve()).lower())

        for rt in cls.detect_runtimes():
            v = rt.get("version")
            path = rt.get("path")
            if isinstance(v, int) and path:
                norm = str(Path(path).resolve()).lower() if Path(path).exists() else str(path).lower()
                if norm not in seen_paths:
                    available.append((v, str(path)))
                    seen_paths.add(norm)
        return available

    @classmethod
    def get_java_for_major(cls, min_major: int, exact: bool = False) -> Optional[str]:
        """Returns the path to an installed Java runtime matching exact major or >= min_major."""
        available = cls._collect_available_runtimes()
        if exact:
            exact_matches = [item for item in available if item[0] == min_major]
            if exact_matches:
                return exact_matches[0][1]
            return None

        matching = sorted((item for item in available if item[0] >= min_major), key=lambda x: x[0])
        if matching:
            return matching[0][1]
        return None

    @classmethod
    def get_available_java_majors(cls) -> List[int]:
        """Returns sorted distinct Java major versions installed on this host/container."""
        majors = sorted({v for v, _ in cls._collect_available_runtimes()})
        return majors or [21]

    @classmethod
    def get_max_available_java_major(cls) -> int:
        """Returns the highest Java major version detected on this host/container."""
        return max(cls.get_available_java_majors())

    @classmethod
    def get_best_java_path(cls, minecraft_version: str) -> str:
        """
        Returns the path to the best installed Java binary matching the Minecraft version.
        Prioritizes container paths (/opt/java/java-XX/bin/java) or detected runtimes matching the target version.
        """
        target_version = cls.get_recommended_java(minecraft_version)

        # 1. Direct container paths check
        candidates = {
            25: Path("/opt/java/java-25/bin/java"),
            21: Path("/opt/java/java-21/bin/java"),
            17: Path("/opt/java/java-17/bin/java")
        }
        if target_version in candidates and candidates[target_version].exists():
            return str(candidates[target_version])

        # 2. Check detected runtimes for an exact version match
        runtimes = cls.detect_runtimes()
        for rt in runtimes:
            if rt.get("version") == target_version:
                return rt["path"]

        # 3. Fallback: closest compatible version or default 'java'
        if target_version >= 21:
            for v in [25, 21]:
                if v in candidates and candidates[v].exists():
                    return str(candidates[v])
                for rt in runtimes:
                    if rt.get("version") == v:
                        return rt["path"]
        elif target_version >= 17:
            for v in [17, 21]:
                if v in candidates and candidates[v].exists():
                    return str(candidates[v])
                for rt in runtimes:
                    if rt.get("version") == v:
                        return rt["path"]

        return "java"
