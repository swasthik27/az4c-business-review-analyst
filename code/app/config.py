"""Settings read from the environment, and the paths the application may use.

`app/__main__.py` loads `code/.env` into the environment before anything else
runs, so this module only reads the environment.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, SecretStr

from app.errors import ConfigError

CODE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = CODE_DIR.parent

Provider = Literal["groq", "gemini"]

# Defaults for each agent; <PROVIDER>_<AGENT>_MODEL in the environment overrides one.
DEFAULT_MODELS: dict[str, dict[str, str]] = {
    "groq": {
        "orchestrator": "openai/gpt-oss-120b",
        "insights": "openai/gpt-oss-120b",
        "validation": "openai/gpt-oss-120b",
        "rules": "openai/gpt-oss-20b",
        "analytics": "openai/gpt-oss-20b",
    },
    "gemini": dict.fromkeys(("orchestrator", "insights", "validation", "rules", "analytics"), "gemini-3.5-flash-lite"),
}


class ProviderSettings(BaseModel):
    """Connection details for one model provider. The key is never printed."""

    model_config = ConfigDict(frozen=True)

    api_key: SecretStr
    base_url: str

    @property
    def configured(self) -> bool:
        return bool(self.api_key.get_secret_value() and self.base_url)


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    data_dir: Path
    primary_provider: Provider
    groq: ProviderSettings
    gemini: ProviderSettings
    models: dict[str, dict[str, str]]
    """Model of each agent, by provider."""
    fallback_provider: Provider | None = None
    mock_system_dir: Path = REPO_DIR / "mock_system"
    trace_dir: Path = CODE_DIR / "out" / "traces"
    quota_file: Path = CODE_DIR / "out" / "quota.json"

    def provider(self, name: Provider) -> ProviderSettings:
        return self.groq if name == "groq" else self.gemini

    def routes(self, agent: str) -> list[tuple[Provider, str]]:
        """Provider and model for an agent, in the order to try them."""
        names = [self.primary_provider]
        if self.fallback_provider and self.provider(self.fallback_provider).configured:
            names.append(self.fallback_provider)
        return [(name, self.models[name][agent]) for name in names]

    @property
    def secrets(self) -> list[str]:
        """Values that must never reach a log."""
        return [p.api_key.get_secret_value() for p in (self.groq, self.gemini)]

    @property
    def database_path(self) -> Path:
        return self.data_dir / "data" / "sales.sqlite"

    @property
    def docs_dir(self) -> Path:
        return self.data_dir / "docs"


def resolve_data_dir(raw: str | None) -> Path:
    """Turn DATA_DIR into a checked absolute path.

    A relative value is relative to the current folder, as in the brief's
    `DATA_DIR=.. python -m app run`. Without a value, the repository is used.
    """
    path = Path(raw.strip()).expanduser() if raw and raw.strip() else REPO_DIR
    path = path.resolve()
    for needed in (path / "data" / "sales.sqlite", path / "docs"):
        if not needed.exists():
            raise ConfigError(
                f"DATA_DIR points to {path}, which has no {needed.relative_to(path).as_posix()}. "
                "Set it to the folder that contains data/ and docs/."
            )
    return path


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    provider = (env.get("LLM_PROVIDER") or "gemini").strip().lower()
    if provider not in ("groq", "gemini"):
        raise ConfigError("LLM_PROVIDER must be 'groq' or 'gemini'.")

    fallback = (env.get("LLM_FALLBACK") or "none").strip().lower()
    if fallback not in ("groq", "gemini", "none"):
        raise ConfigError("LLM_FALLBACK must be 'groq', 'gemini' or 'none'.")

    def settings_for(prefix: str) -> ProviderSettings:
        return ProviderSettings(
            api_key=SecretStr((env.get(f"{prefix}_API_KEY") or "").strip()),
            base_url=(env.get(f"{prefix}_BASE_URL") or "").strip().rstrip("/"),
        )

    return Settings(
        data_dir=resolve_data_dir(env.get("DATA_DIR")),
        primary_provider=provider,
        fallback_provider=fallback if fallback not in ("none", provider) else None,
        groq=settings_for("GROQ"),
        gemini=settings_for("GEMINI"),
        models={
            name: {
                agent: (env.get(f"{name.upper()}_{agent.upper()}_MODEL") or "").strip() or default
                for agent, default in defaults.items()
            }
            for name, defaults in DEFAULT_MODELS.items()
        },
    )
