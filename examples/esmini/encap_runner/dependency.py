# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Install the pinned, prebuilt esmini demo bundle in a local cache."""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import stat
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from encap_kit.scenarios.common import ESMINI_LOCK, read_resource


def cache_directory() -> Path:
    override = os.environ.get("ENCAP_ESMINI_CACHE")
    if override:
        return Path(override).expanduser().resolve()
    cache_home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache").expanduser()
    return cache_home / "encap-kit" / "esmini"


def _matches_installation(install: Path, lock: dict) -> bool:
    executable = install / "bin" / "esmini"
    library = install / "bin" / "libesminiLib.so"
    return (
        os.access(executable, os.X_OK)
        and library.is_file()
        and (install / "resources" / "model_ids.txt").is_file()
        and _sha256(executable) == lock["executable_sha256"]
        and _sha256(library) == lock["library_sha256"]
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_bundle(archive: Path, staging: Path) -> Path:
    with ZipFile(archive) as package:
        for member in package.infolist():
            name = PurePosixPath(member.filename)
            mode = member.external_attr >> 16
            if name.parts[:1] != ("esmini-demo",) or ".." in name.parts or stat.S_ISLNK(mode):
                raise ValueError(f"Unexpected esmini archive entry: {member.filename}")
            target = Path(package.extract(member, staging))
            if not member.is_dir() and mode & 0o111:
                target.chmod(0o755)
    return staging / "esmini-demo"


def get_esmini(cache_dir: Path | None = None) -> Path:
    """Return the absolute executable path; keep the upstream resources beside bin/."""
    lock = json.loads(read_resource(ESMINI_LOCK))
    host = f"{platform.system()}-{platform.machine()}"
    if host != lock["platform"]:
        raise RuntimeError(f"esmini is pinned for {lock['platform']}, current host is {host}")

    import fcntl  # Linux flock also releases the lock if the downloading process exits.

    cache_dir = (cache_dir if cache_dir is not None else cache_directory()).resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    install = cache_dir / f"{lock['version']}-{lock['sha256'][:16]}"
    executable = install / "bin" / "esmini"
    with (cache_dir / ".install.lock").open("a") as installation_lock:
        fcntl.flock(installation_lock, fcntl.LOCK_EX)
        if _matches_installation(install, lock):
            return executable

        with TemporaryDirectory(dir=cache_dir) as temp:
            staging = Path(temp)
            archive = staging / "bundle.zip"
            digest = hashlib.sha256()
            with urlopen(lock["url"], timeout=60) as source, archive.open("wb") as target:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
                    target.write(chunk)
            if digest.hexdigest() != lock["sha256"]:
                raise ValueError(f"SHA-256 mismatch for {lock['url']}: got {digest.hexdigest()}")

            bundle = _extract_bundle(archive, staging)
            if not _matches_installation(bundle, lock):
                raise ValueError("Extracted esmini installation does not match the lock file")
            if install.exists():
                install.rename(staging / "replaced")
            bundle.rename(install)
    return executable
