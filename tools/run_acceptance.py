# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Run the public acceptance tests using the installed ENCAP Kit wheel."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests" / "acceptance"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--esmini", action="store_true", help="Run the full esmini example suite")
    mode.add_argument("--esmini-smoke", action="store_true", help="Run the I71 and External AEB example")
    args = parser.parse_args()
    env = {name: value for name, value in os.environ.items() if name not in ("PYTHONPATH", "PYTHONHOME")}
    tests = [("test_kit_" + name + ".py",) for name in ("scenarios", "lifecycle", "reports", "docs")]
    if args.esmini:
        tests.append(("test_esmini_example.py",))
    elif args.esmini_smoke:
        tests.append(("test_esmini_example.py", "EsminiExample.test_reference_and_external_aeb"))
    with TemporaryDirectory(prefix="encap-acceptance-") as work:
        for name, *selection in tests:
            subprocess.run([sys.executable, "-I", str(TESTS / name), "-v", *selection], cwd=work, env=env, check=True)


if __name__ == "__main__":
    main()
