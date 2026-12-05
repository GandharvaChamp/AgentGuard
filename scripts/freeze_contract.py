"""Freeze the API contract: records contracts/openapi.yaml's version and SHA-256 in contracts/FROZEN.json.

After this, tests/test_contract.py fails if the YAML changes without re-running this script, so a contract change is
always a deliberate, reviewed act (PR labelled `contract`, other person's approval), never an accident.

    python scripts/freeze_contract.py
"""
import hashlib
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "contracts" / "openapi.yaml"
FROZEN = ROOT / "contracts" / "FROZEN.json"


def spec_sha256() -> str:
    data = SPEC.read_bytes().replace(b"\r\n", b"\n")  # same hash on Windows and Linux checkouts
    return hashlib.sha256(data).hexdigest()


if __name__ == "__main__":
    version = yaml.safe_load(SPEC.read_text())["info"]["version"]
    FROZEN.write_text(json.dumps({"version": version, "sha256": spec_sha256()}, indent=2) + "\n")
    print(f"froze contract v{version} ({spec_sha256()[:12]}...) -> {FROZEN.relative_to(ROOT)}")
