# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Seal and verify testbench-relative files with SHA-256."""

from hashlib import file_digest
from pathlib import Path, PurePosixPath

from encap_kit.contracts import COPYRIGHT, SCHEMA_VERSION


class RunFailure(RuntimeError):
    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def matches_esmini_metadata(observed: dict | None, expected: dict) -> bool:
    # Historical native captures recorded the executable and library hashes only.
    return observed == expected or observed == {key: value for key, value in expected.items() if key != "sha256"}


def evidence_files(project: Path) -> dict[str, Path]:
    inventory = {}
    for path in sorted(project.rglob("*")):
        relative = path.relative_to(project)
        if path.is_symlink():
            raise ValueError(f"Unexpected symbolic link in testbench: {relative.as_posix()}")
        if path.is_file() and relative.as_posix() != "checksums.json" and not any(
            fragment.startswith(".") for fragment in relative.parts
        ):
            inventory[relative.as_posix()] = path
    return inventory


def build_checksums(project: Path) -> dict:
    return {
        "_copyright": COPYRIGHT, "schema_version": SCHEMA_VERSION,
        "sha256": {relative: digest(path) for relative, path in evidence_files(project).items()},
    }


def verify_checksums(project: Path, document: dict, rows: list[dict]) -> int:
    if document.get("schema_version") != SCHEMA_VERSION or not isinstance(document.get("sha256"), dict):
        raise ValueError("Unsupported testbench checksum document")
    inventory = evidence_files(project)
    cases = {row["job_id"]: row["case_id"] for row in rows}

    def explain(filename: str) -> str:
        parts = PurePosixPath(filename).parts
        if len(parts) > 2 and parts[0] == "jobs" and parts[1] in cases:
            return f"{cases[parts[1]]}: {filename}"
        return filename

    expected = document["sha256"]
    if inventory.keys() != expected.keys():
        missing = [explain(name) for name in sorted(expected.keys() - inventory.keys())]
        extra = [explain(name) for name in sorted(inventory.keys() - expected.keys())]
        raise ValueError(f"Evidence inventory mismatch, missing={missing}, extra={extra}")
    for relative, path in inventory.items():
        if digest(path) != expected[relative]:
            raise ValueError(f"SHA-256 mismatch for {explain(relative)}")
    return len(inventory)
