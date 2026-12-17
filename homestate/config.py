"""Settings and YAML configuration loading."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = Path(os.environ.get("HOMESTATE_CONFIG_DIR", ROOT / "config"))


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for raw in env.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.split(" #", 1)[0].strip()  # allow trailing comments
        os.environ.setdefault(k.strip(), v)


_load_dotenv()


def _db_url(url: str) -> str:
    """Hosts such as Render and Heroku hand out postgres:// URLs; SQLAlchemy needs the psycopg (v3) driver named."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=lambda: _db_url(os.environ.get("DATABASE_URL", "sqlite:///homestate.db")))
    admin_user: str = field(default_factory=lambda: os.environ.get("ADMIN_USER", "admin"))
    admin_password: str = field(default_factory=lambda: os.environ.get("ADMIN_PASSWORD", ""))
    company_name: str = field(default_factory=lambda: os.environ.get("COMPANY_NAME", "HomeState Roofing & Gutters"))
    company_postal_address: str = field(default_factory=lambda: os.environ.get("COMPANY_POSTAL_ADDRESS", ""))
    company_phone: str = field(default_factory=lambda: os.environ.get("COMPANY_PHONE", ""))
    company_licenses: str = field(default_factory=lambda: os.environ.get("COMPANY_LICENSES", ""))
    # Render sets RENDER_EXTERNAL_URL automatically; PUBLIC_BASE_URL wins once you add your own domain.
    public_base_url: str = field(default_factory=lambda: (os.environ.get("PUBLIC_BASE_URL")
                                                          or os.environ.get("RENDER_EXTERNAL_URL") or "http://localhost:8000").rstrip("/"))
    census_api_key: str = field(default_factory=lambda: os.environ.get("CENSUS_API_KEY", ""))
    nws_user_agent: str = field(default_factory=lambda: os.environ.get("NWS_USER_AGENT", "homestate-leads"))
    anthropic_model: str = field(default_factory=lambda: os.environ.get("HOMESTATE_AI_MODEL", "claude-opus-5-5"))
    ai_enabled: bool = field(default_factory=lambda: bool(os.environ.get("ANTHROPIC_API_KEY")))
    # Marketing / SEO (all optional)
    ga4_id: str = field(default_factory=lambda: os.environ.get("GA4_MEASUREMENT_ID", ""))
    google_ads_id: str = field(default_factory=lambda: os.environ.get("GOOGLE_ADS_ID", ""))
    google_ads_conversion_label: str = field(default_factory=lambda: os.environ.get("GOOGLE_ADS_CONVERSION_LABEL", ""))
    meta_pixel_id: str = field(default_factory=lambda: os.environ.get("META_PIXEL_ID", ""))
    google_review_url: str = field(default_factory=lambda: os.environ.get("GOOGLE_REVIEW_URL", ""))
    google_site_verification: str = field(default_factory=lambda: os.environ.get("GOOGLE_SITE_VERIFICATION", ""))
    slack_webhook_url: str = field(default_factory=lambda: os.environ.get("SLACK_WEBHOOK_URL", ""))


def settings() -> Settings:
    return Settings()


def _yaml(name: str) -> dict:
    return yaml.safe_load((CONFIG_DIR / name).read_text())


@lru_cache
def territories_config() -> dict:
    return _yaml("territories.yaml")


@lru_cache
def sources_config() -> dict:
    return _yaml("sources.yaml")["sources"]


@lru_cache
def scoring_config() -> dict:
    return _yaml("scoring.yaml")


def county_name(fips: str | None) -> str:
    for t in territories_config()["territories"]:
        if t["fips"] == fips:
            return t["name"]
    return fips or "Unknown"


def county_state(fips: str | None) -> str | None:
    for t in territories_config()["territories"]:
        if t["fips"] == fips:
            return t["state"]
    return None
