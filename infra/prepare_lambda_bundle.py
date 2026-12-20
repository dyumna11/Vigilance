"""Stage a minimal Lambda source bundle in infra/lambda_src for AWS SAM builds."""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
BUNDLE_DIR = ROOT_DIR / "infra" / "lambda_src"

RUNTIME_REQUIREMENTS = [
    "boto3>=1.35.0",
    "cedarpy>=4.12.0",
    "pydantic>=2.9.0",
    "PyYAML>=6.0.2",
    "strands-agents>=1.70.0",
]


def _ignore_backend(_dir: str, names: list[str]) -> set[str]:
    return {n for n in names if n == "__pycache__" or n.endswith((".pyc", ".pyo"))}


def _ignore_data(_dir: str, names: list[str]) -> set[str]:
    return {n for n in names if n == "local_dynamodb_state.json"}


def stage_bundle() -> None:
    if BUNDLE_DIR.exists():
        shutil.rmtree(BUNDLE_DIR)
    BUNDLE_DIR.mkdir(parents=True, exist_ok=True)

    shutil.copytree(ROOT_DIR / "backend", BUNDLE_DIR / "backend", ignore=_ignore_backend)
    shutil.copytree(ROOT_DIR / "data", BUNDLE_DIR / "data", ignore=_ignore_data)
    shutil.copytree(ROOT_DIR / "policies", BUNDLE_DIR / "policies")

    (BUNDLE_DIR / "requirements.txt").write_text(
        "\n".join(RUNTIME_REQUIREMENTS) + "\n",
        encoding="utf-8",
    )
    print(f"Staged minimal Lambda bundle at {BUNDLE_DIR}")


if __name__ == "__main__":
    stage_bundle()
