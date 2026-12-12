"""Config + secret loading. Secrets are read from the environment only and never logged."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


@lru_cache(maxsize=1)
def config() -> dict:
    path = Path(os.environ.get("AISIGNAL_CONFIG") or ROOT / "config.yaml")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def path_of(key: str) -> Path:
    p = Path(config()["paths"][key])
    return p if p.is_absolute() else ROOT / p


def db_path() -> Path:
    return Path(os.environ["AISIGNAL_DB"]) if os.environ.get("AISIGNAL_DB") else path_of("db")


def load_env() -> None:
    """Load KEY=VALUE pairs from AISIGNAL_ENV_FILE (or ./.env) without overriding the environment.

    Values are never printed. Set AISIGNAL_ENV_FILE=/dev/null to skip.
    """
    env_file = os.environ.get("AISIGNAL_ENV_FILE")
    path = Path(env_file) if env_file else ROOT / ".env"
    if env_file in {"", "/dev/null"} or not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key and key not in os.environ:
            os.environ[key] = value.strip().strip('"').strip("'")


def vertex_key() -> str:
    load_env()
    return (os.environ.get("VERTEX_API_KEY") or "").strip()
