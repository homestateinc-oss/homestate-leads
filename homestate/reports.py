"""KPIs, daily/weekly/monthly reports and outcome-based scoring calibration."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import county_name
from .db import Campaign, Lead, Property, Stage, StageHistory, StormEvent

OPEN = [s for s in Stage if s not in (Stage.won, Stage.lost, Stage.not_qualified, Stage.do_not_contact)]


def kpis(s: Session, today: date | None = None) -> dict:
    today = today or date.today()
    start_day = datetime.combine(today, datetime.min.time())
    leads = s.scalars(select(Lead)).all()
    won = [l for l in leads if l.stage == Stage.won]
    closed = [l for l in leads if l.stage in (Stage.won, Stage.lost)]
    spend = s.scalar(select(func.coalesce(func.sum(Campaign.spend_to_date), 0))) or 0
    qualified = [l for l in leads if l.score >= 60]
    return {
        "total": len(leads),
        "new_today": sum(1 for l in leads if l.created_at >= start_day),
        "new_week": sum(1 for l in leads if l.created_at >= start_day - timedelta(days=7)),
        "new_month": sum(1 for l in leads if l.created_at >= start_day - timedelta(days=30)),
        "qualified": len(qualified),
        "high_priority": sum(1 for l in leads if l.score >= 75),
        "active_inquiries": sum(1 for l in leads if any(c.startswith("Active") for c in (l.categories or []))
                                and l.stage in OPEN),
        "awaiting_validation": sum(1 for l in leads if l.stage in (Stage.discovered, Stage.researched) and l.score >= 60),
        "inspections_scheduled": sum(1 for l in leads if l.stage == Stage.inspection_scheduled),
        "pipeline_value": round(sum(l.estimated_value or 0 for l in leads if l.stage in OPEN and l.score >= 60
                                    and l.stage not in (Stage.discovered, Stage.researched)), 0),
        "won_revenue": round(sum(l.actual_value or 0 for l in won), 0),
        "avg_project_value": round(sum(l.actual_value or 0 for l in won) / len(won), 0) if won else None,
        "conversion_rate": round(len(won) / len(closed), 3) if closed else None,
        "marketing_spend": spend,
        "cost_per_qualified_lead": round(spend / len(qualified), 0) if qualified and spend else None,
        "cac": round(spend / len(won), 0) if won and spend else None,
        "roi": round((sum(l.actual_value or 0 for l in won) - spend) / spend, 2) if spend else None,
    }


def by_county(s: Session) -> list[dict]:
    rows = defaultdict(lambda: {"leads": 0, "qualified": 0, "roof": 0, "gutter": 0, "both": 0, "won": 0, "revenue": 0.0,
                                "storm": 0})
    for l in s.scalars(select(Lead)):
        r = rows[l.property.county_fips]
        r["leads"] += 1
        r["qualified"] += l.score >= 60
        cats = l.categories or []
        r["both"] += "Potential roof and gutter replacement" in cats
        r["roof"] += "Potential roof replacement" in cats
        r["gutter"] += "Potential gutter replacement" in cats
        r["storm"] += "Storm-related inspection opportunity" in cats
        if l.stage == Stage.won:
            r["won"] += 1
            r["revenue"] += l.actual_value or 0
    return sorted([{"fips": k, "county": county_name(k), **v} for k, v in rows.items()], key=lambda x: -x["qualified"])


def by_zip(s: Session, limit: int = 25) -> list[dict]:
    rows = defaultdict(lambda: {"leads": 0, "qualified": 0, "score_sum": 0})
    for l in s.scalars(select(Lead)):
        r = rows[(l.property.zip, l.property.county_fips)]
        r["leads"] += 1
        r["qualified"] += l.score >= 60
        r["score_sum"] += l.score
    out = [{"zip": z, "county": county_name(c), "leads": v["leads"], "qualified": v["qualified"],
            "avg_score": round(v["score_sum"] / v["leads"])} for (z, c), v in rows.items()]
    return sorted(out, key=lambda x: (-x["qualified"], -x["avg_score"]))[:limit]


def pipeline_counts(s: Session) -> list[tuple[str, int]]:
    c = Counter(l.stage for l in s.scalars(select(Lead)))
    return [(st.value, c.get(st, 0)) for st in Stage]


def source_performance(s: Session) -> list[dict]:
    rows = defaultdict(lambda: {"leads": 0, "won": 0, "revenue": 0.0})
    for l in s.scalars(select(Lead)):
        key = l.campaign or l.source
        rows[key]["leads"] += 1
        if l.stage == Stage.won:
            rows[key]["won"] += 1
            rows[key]["revenue"] += l.actual_value or 0
    return sorted([{"source": k, **v, "win_rate": round(v["won"] / v["leads"], 3) if v["leads"] else 0}
                   for k, v in rows.items()], key=lambda x: -x["revenue"])


def daily_report(s: Session) -> str:
    k = kpis(s)
    top = s.scalars(select(Lead).where(Lead.stage.in_(OPEN)).order_by(Lead.score.desc()).limit(15)).all()
    storms = s.scalars(select(StormEvent).where(StormEvent.event_date >= date.today() - timedelta(days=3),
                                                StormEvent.severe.is_(True))).all()
    lines = [f"# Daily lead report - {date.today().isoformat()}", "",
             f"New today: {k['new_today']} | Qualified (60+): {k['qualified']} | High priority (75+): {k['high_priority']} | "
             f"Active inquiries: {k['active_inquiries']} | Awaiting validation: {k['awaiting_validation']}", ""]
    if storms:
        lines += ["## Severe weather (last 3 days)", ""]
        lines += [f"- {e.event_date} {e.event_type} {e.magnitude or ''} near {e.location}, {e.county} {e.state} ({e.source})" for e in storms]
        lines.append("")
    lines += ["## Top open opportunities", "", "| Lead | Address | County | Score | Roof | Gutter | Conf. | Category | Stage |",
              "|---|---|---|---|---|---|---|---|---|"]
    for l in top:
        p = l.property
        lines.append(f"| {l.code} | {p.address_line} {p.zip} | {county_name(p.county_fips)} | {l.score} | {l.roof_score} | "
                     f"{l.gutter_score} | {l.confidence} | {(l.categories or [''])[0]} | {l.stage.value} |")
    return "\n".join(lines)


def weekly_report(s: Session) -> str:
    lines = [f"# Weekly sales & marketing report - week ending {date.today().isoformat()}", "", "## Counties", "",
             "| County | Leads | Qualified | Roof | Gutter | Both | Storm | Won | Revenue |", "|---|---|---|---|---|---|---|---|---|"]
    for r in by_county(s):
        lines.append(f"| {r['county']} | {r['leads']} | {r['qualified']} | {r['roof']} | {r['gutter']} | {r['both']} | "
                     f"{r['storm']} | {r['won']} | ${r['revenue']:,.0f} |")
    lines += ["", "## Top ZIP codes", "", "| ZIP | County | Leads | Qualified | Avg score |", "|---|---|---|---|---|"]
    lines += [f"| {r['zip']} | {r['county']} | {r['leads']} | {r['qualified']} | {r['avg_score']} |" for r in by_zip(s, 15)]
    lines += ["", "## Lead sources", "", "| Source/campaign | Leads | Won | Win rate | Revenue |", "|---|---|---|---|---|"]
    lines += [f"| {r['source']} | {r['leads']} | {r['won']} | {r['win_rate']:.0%} | ${r['revenue']:,.0f} |" for r in source_performance(s)]
    lines += ["", "## Budget recommendation", "", budget_recommendation(s)]
    return "\n".join(lines)


def budget_recommendation(s: Session) -> str:
    perf = [r for r in source_performance(s) if r["leads"] >= 10]
    if not perf:
        return "Not enough closed outcomes yet (need >= 10 leads per source). Keep Tier 1 search budgets even."
    best = max(perf, key=lambda r: r["revenue"] / r["leads"])
    return f"Highest revenue per lead: **{best['source']}** (${best['revenue'] / best['leads']:,.0f}/lead). Consider shifting 10-20% of budget toward it; human approval required."


def calibrate(s: Session) -> dict:
    """Compare score bands with real outcomes. Uses only closed leads (won/lost) - never inferred
    labels - and only *recommends* weight changes; a person must edit config/scoring.yaml."""
    closed = s.scalars(select(Lead).where(Lead.stage.in_([Stage.won, Stage.lost]))).all()
    bands = defaultdict(lambda: [0, 0])
    factor_win = defaultdict(lambda: [0, 0])
    for l in closed:
        band = (l.score // 10) * 10
        bands[band][0] += l.stage == Stage.won
        bands[band][1] += 1
        for svc in ("roof", "gutter"):
            for f in (l.explanation or {}).get(svc, {}).get("factors", []):
                if f["points"] > 0:
                    factor_win[f"{svc}.{f['factor']}"][0] += l.stage == Stage.won
                    factor_win[f"{svc}.{f['factor']}"][1] += 1
    base = sum(1 for l in closed if l.stage == Stage.won) / len(closed) if closed else None
    recs = []
    for k, (w, n) in factor_win.items():
        if n >= 20 and base:
            lift = (w / n) / base if base else 0
            if lift > 1.3:
                recs.append(f"{k}: win rate {w / n:.0%} vs base {base:.0%} (n={n}) - consider raising its max points")
            elif lift < 0.7:
                recs.append(f"{k}: win rate {w / n:.0%} vs base {base:.0%} (n={n}) - consider lowering its max points")
    return {"closed_leads": len(closed), "base_win_rate": base,
            "win_rate_by_score_band": {b: {"won": w, "n": n, "rate": round(w / n, 3)} for b, (w, n) in sorted(bands.items())},
            "recommendations": recs or ["Need >= 20 closed leads per factor before recommending changes."]}


def monthly_report(s: Session) -> str:
    k = kpis(s)
    cal = calibrate(s)
    lines = [f"# Monthly growth report - {date.today():%B %Y}", "",
             f"Won revenue: ${k['won_revenue']:,.0f} | Avg project: {k['avg_project_value'] or 'n/a'} | "
             f"Conversion: {k['conversion_rate'] if k['conversion_rate'] is not None else 'n/a'} | CAC: {k['cac'] or 'n/a'} | ROI: {k['roi'] or 'n/a'}",
             "", "## Scoring calibration (closed outcomes only)", ""]
    for b, v in cal["win_rate_by_score_band"].items():
        lines.append(f"- Score {b}-{b + 9}: {v['won']}/{v['n']} won ({v['rate']:.0%})")
    lines += [f"- {r}" for r in cal["recommendations"]]
    lines += ["", "## 30-day plan", "",
              "1. Concentrate canvassing/mail in the top 5 ZIPs by qualified leads (see weekly report).",
              "2. Re-run permit ingestion for Tier 1 counties to refresh 'no roof permit' signals.",
              "3. Review draft campaigns and approve only those with zero lint issues.",
              "4. Ask every won customer for a review and yard-sign permission.",
              "5. Apply calibration recommendations above only after a person reviews them."]
    return "\n".join(lines)
