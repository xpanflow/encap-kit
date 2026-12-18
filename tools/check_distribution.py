# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Check that the source distribution and wheel contain the expected inputs."""

import argparse
from email.parser import BytesParser
from pathlib import Path
import tarfile
import tomllib
import zipfile


ROOT = Path(__file__).resolve().parents[1]
RESOURCE_DIR = "encap_kit/resources/"
LICENSE_DIR = ".dist-info/licenses/"


def expected_resources() -> set[str]:
    path = ROOT / "MANIFEST.in"
    return {entry.removeprefix("include ") for entry in path.read_text().splitlines() if entry.startswith("include ")}


def same_bytes(data: bytes, path: str) -> None:
    if data != (ROOT / path).read_bytes():
        raise ValueError(f"{path} differs from its source")


def check_archives(sdist: Path, wheel: Path) -> int:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    resources = expected_resources()
    licenses = set(project["license-files"])
    with tarfile.open(sdist) as archive:
        members = {member.name.split("/", 1)[1]: member for member in archive.getmembers() if member.isfile()}
        for name in sorted(resources | licenses):
            with archive.extractfile(members[name]) as source:
                same_bytes(source.read(), name)

    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names):
            raise ValueError("The wheel contains duplicate entries")
        actual_resources = {name.removeprefix(RESOURCE_DIR) for name in names if name.startswith(RESOURCE_DIR)}
        if actual_resources != resources:
            raise ValueError(f"Unexpected wheel resources: {sorted(actual_resources ^ resources)}")
        for name in sorted(resources):
            same_bytes(archive.read(RESOURCE_DIR + name), name)
        actual_licenses = {name.split(LICENSE_DIR, 1)[1]: name for name in names if LICENSE_DIR in name}
        if set(actual_licenses) != licenses:
            raise ValueError(f"Unexpected wheel license files: {sorted(set(actual_licenses) ^ licenses)}")
        for name in sorted(licenses):
            same_bytes(archive.read(actual_licenses[name]), name)

        metadata_file, = (name for name in names if name.endswith(".dist-info/METADATA"))
        metadata = BytesParser().parsebytes(archive.read(metadata_file))
        for field, key in (("Name", "name"), ("Version", "version"), ("License-Expression", "license"),
                           ("Requires-Python", "requires-python")):
            if metadata[field] != project[key]:
                raise ValueError(f"Wheel {field} differs from the project metadata")
        required = {value.replace(" ", "") for value in metadata.get_all("Requires-Dist", [])}
        if required != set(project["dependencies"]):
            raise ValueError(f"Unexpected wheel dependencies: {sorted(required)}")
        metadata_dir = metadata_file.rsplit("/", 1)[0] + "/"
        if any(not name.startswith(("encap_kit/", metadata_dir)) for name in names):
            raise ValueError("The wheel contains files outside the Kit package and its metadata")
    return len(resources)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdist", type=Path)
    parser.add_argument("wheel", type=Path)
    args = parser.parse_args()
    count = check_archives(args.sdist, args.wheel)
    print(f"Verified {count} resources, license files and wheel metadata")


if __name__ == "__main__":
    main()
