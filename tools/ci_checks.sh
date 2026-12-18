#!/usr/bin/env bash
# Copyright (c) 2026 Xiao Pan. All rights reserved.
set -euo pipefail

if [[ $# -lt 2 || ( $1 != quick && $1 != r08 ) || $2 != /* ]]; then
    echo "Usage: bash tools/ci_checks.sh {quick|r08} /absolute/new/output-directory [--historical-project PATH ...]" >&2
    exit 2
fi
mode=$1
output=$(realpath -m "$2")
shift 2
if [[ $mode == quick && $# -ne 0 ]]; then
    echo "Historical evidence is checked in r08 mode" >&2
    exit 2
fi

repo=$(cd "$(dirname "$0")/.." && pwd)
if [[ $output == "$repo" || $output == "$repo/"* ]]; then
    echo "Use an output directory outside the checkout" >&2
    exit 2
fi
mkdir "$output"
unset PYTHONPATH PYTHONHOME
export PIP_DISABLE_PIP_VERSION_CHECK=1
cd "$repo"
python3 -m venv "$output/build"
build_python="$output/build/bin/python"
"$build_python" -m pip install build==1.2.2.post1 setuptools==80.9.0 wheel==0.45.1 packaging==25.0 pyproject-hooks==1.2.0
"$build_python" -m build --no-isolation --outdir "$output/dist"
python3 tools/check_distribution.py "$output/dist/"*.tar.gz "$output/dist/"*.whl
python3 tools/check_documentation.py
PYTHONPATH=src python3 -m unittest discover -s tests/unit -v

python3 -m venv "$output/runtime"
runtime_python="$output/runtime/bin/python"
"$runtime_python" -m pip install -c tools/kit-constraints.txt "$output/dist/"*.whl -r examples/esmini/requirements.txt
"$runtime_python" -m pip check
export ENCAP_ESMINI_CACHE="${ENCAP_ESMINI_CACHE:-$output/simulator}"
if [[ $mode == quick ]]; then
    "$runtime_python" tools/run_acceptance.py --esmini-smoke
else
    "$runtime_python" tools/run_acceptance.py --esmini
    "$runtime_python" tools/run_r08.py "$output/r08" "$@"
fi
