"""Scheduled workflows (called by cron, n8n, or the /api/jobs endpoints)."""
from __future__ import annotations

import logging
import traceback
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import select

from .config import scoring_config, sources_config, territories_config
from .db import JobRun, Lead, SessionLocal, Stage, utcnow
from .ingest import ingest_census, ingest_parcels, ingest_permits, ingest_storms_for_day, score_all
from .leads import match_storms_to_properties, sync_territories
from .marketing import draft_search_campaigns, storm_report
from .notify import notify_team
from .reports import daily_report, monthly_report, weekly_report

log = logging.getLogger("homestate.jobs")
REPORT_DIR = Path("exports/reports")


def _run(name: str, steps: list[tuple[str, callable]]) -> dict:
    s = SessionLocal()
    run = JobRun(job=name)
    s.add(run)
    s.commit()
    summary, ok = {}, True
    for label, fn in steps:
        try:
            summary[label] = fn(s)
        except Exception as e:  # noqa: BLE001 - one failing source must not stop the rest
            ok = False
            summary[label] = {"error": str(e)[:300]}
            log.error("%s/%s failed: %s", name, label, traceback.format_exc())
            s.rollback()
    run.finished_at, run.ok, run.summary = utcnow(), ok, _jsonable(summary)
    s.add(run)
    s.commit()
    s.close()
    return summary


def _jsonable(x):
    if isinstance(x, dict):
        return {k: _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    return x if isinstance(x, (int, float, str, bool, type(None))) else str(x)


def _write(name: str, text: str) -> str:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    p = REPORT_DIR / name
    p.write_text(text)
    return str(p)


def daily(full_permits: bool = False) -> dict:
    yesterday = date.today() - timedelta(days=1)
    steps = [("territories", sync_territories),
             ("storms_spc", lambda s: ingest_storms_for_day(s, yesterday))]
    for src, cfg in sources_config().items():
        if src.endswith("_permits"):
            since = None if full_permits else date.today() - timedelta(days=7)
            steps.append((f"permits:{src}", lambda s, src=src, since=since: ingest_permits(s, src, since=since)))
    radius = scoring_config()["storm"]["radius_miles"]
    steps += [
        ("storm_matching", lambda s: match_storms_to_properties(s, radius)),
        ("scoring", score_all),
        ("report", lambda s: _write(f"daily-{date.today()}.md", daily_report(s))),
        ("alerts", _alert_high_priority),
    ]
    return _run("daily", steps)


def _alert_high_priority(s) -> int:
    hot = s.scalars(select(Lead).where(Lead.score >= 75, Lead.stage.in_([Stage.discovered, Stage.researched,
                                                                          Stage.interested]))).all()
    fresh = [l for l in hot if l.last_scored_at and (utcnow() - l.created_at).days <= 1]
    if fresh:
        notify_team("High-priority opportunities today:\n" + "\n".join(
            f"- {l.code} score {l.score} ({', '.join(l.categories[:2])}) {l.property.address_line} {l.property.zip}" for l in fresh[:20]))
    return len(fresh)


def discover(counties: list[str] | None = None, storm_days: int = 90, permit_days: int = 365) -> dict:
    """Find leads now: pull public property records, recent permits and storm reports for the chosen counties,
    match storms to homes and score everything. The monthly job keeps this fresh afterwards."""
    terrs = [t for t in territories_config()["territories"] if not counties or t["fips"] in counties]
    steps = [("territories", sync_territories)]
    for t in terrs:
        if t.get("adapter"):
            steps.append((f"parcels:{t['fips']}", lambda s, f=t["fips"], a=t["adapter"]: ingest_parcels(s, f, a)))
    wanted = {t["fips"] for t in terrs}
    for src, cfg in sources_config().items():
        if src.endswith("_permits") and (not counties or cfg.get("county_fips") in wanted):
            since = date.today() - timedelta(days=permit_days)
            steps.append((f"permits:{src}", lambda s, src=src, since=since: ingest_permits(s, src, since=since)))
    steps.append(("storms_spc", lambda s: _storm_backfill(s, storm_days)))
    radius = scoring_config()["storm"]["radius_miles"]
    steps += [("storm_matching", lambda s: match_storms_to_properties(s, radius)), ("scoring", score_all),
              ("alerts", _alert_high_priority)]
    return _run("discover", steps)


def _storm_backfill(s, days: int) -> dict:
    total, failed = 0, 0
    for i in range(1, days + 1):
        try:
            total += ingest_storms_for_day(s, date.today() - timedelta(days=i))
        except Exception:  # noqa: BLE001 - SPC has gaps; skip a missing day
            failed += 1
            s.rollback()
    return {"events": total, "days_skipped": failed}


def weekly() -> dict:
    steps = [("campaign_drafts", lambda s: len(draft_search_campaigns(s))),
             ("storm_report", lambda s: len(storm_report(s, 7))),
             ("report", lambda s: _write(f"weekly-{date.today()}.md", weekly_report(s)))]
    return _run("weekly", steps)


def monthly() -> dict:
    steps = []
    for t in territories_config()["territories"]:
        steps.append((f"census:{t['fips']}", lambda s, f=t["fips"]: ingest_census(s, f)))
        if t.get("adapter") and t["tier"] == 1:
            steps.append((f"parcels:{t['fips']}", lambda s, f=t["fips"], a=t["adapter"]: ingest_parcels(s, f, a)))
    steps += [("scoring", score_all), ("report", lambda s: _write(f"monthly-{date.today():%Y-%m}.md", monthly_report(s)))]
    return _run("monthly", steps)
