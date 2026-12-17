# homestate-leads

AI-assisted lead intelligence for residential roof and gutter replacement in the Washington, D.C.
metro area. Tier 1: Montgomery and Howard counties (MD), Fairfax and Arlington counties (VA).

It finds and scores properties from public records, storm reports and neighborhood statistics,
captures inbound requests (quote form and AI booking assistant), runs a CRM pipeline, drafts
marketing campaigns for human approval, and blocks any outbound contact without the legal basis
for it.

## What's in the box

| Area | Where |
|---|---|
| Scoring engine (0-100 roof & gutter, caps, explanations) | `homestate/scoring.py`, `config/scoring.yaml` |
| Data connectors: MD SDAT, county GIS (ArcGIS), Socrata permits, NOAA SPC, NWS, Census ACS | `homestate/sources/`, `homestate/ingest.py`, `config/sources.yaml` |
| Deduplicated property + evidence database (SQLite → Postgres/Supabase) | `homestate/db.py`, `db/schema.sql` |
| Compliance gate (consent, DNC/suppression, calling hours, approvals, claim lint) | `homestate/compliance.py` |
| Inbound intake + AI booking assistant | `homestate/intake.py`, `homestate/agent/sales.py` |
| Dashboard, CRM, quote form, landing pages | `homestate/web/` |
| Marketing drafts, mail lists, neighborhood plans, storm reports | `homestate/marketing.py` |
| Daily / weekly / monthly workflows, reports, calibration | `homestate/jobs.py`, `homestate/reports.py`, `workflows/` |
| Design docs (architecture, data sources, costs, scoring, compliance, roadmap, deployment) | `docs/` |

## Quick start

```bash
pip install -e ".[dev,ai]"
```

```bash
DATABASE_URL=sqlite:///demo.db homestate demo
```

```bash
DATABASE_URL=sqlite:///demo.db ADMIN_PASSWORD=demo homestate serve
```

Open http://127.0.0.1:8000/dashboard (user `admin`, password `demo`). Demo data is synthetic and
clearly labeled ("Demo" street names, source "DEMO DATA (synthetic)").

For production setup see [docs/08-deployment-and-integrations.md](docs/08-deployment-and-integrations.md).

## Docs

1. [Architecture, AI agents, workflows](docs/01-architecture.md)
2. [Data sources by county + access assessment](docs/02-data-sources.md)
3. [Technology stack + monthly cost estimate](docs/03-stack-and-costs.md)
4. [Lead scoring methodology](docs/04-lead-scoring.md)
5. [Dashboard design + database schema](docs/05-dashboard-and-schema.md)
6. [Legal & compliance safeguards](docs/06-compliance.md)
7. [Roadmap + MVP status](docs/07-mvp-plan.md)
8. [Deployment + credentials checklist](docs/08-deployment-and-integrations.md)

## CLI

`homestate --help`: `init-db`, `sources`, `ingest-parcels`, `ingest-permits`, `ingest-storms`,
`ingest-census`, `import-csv`, `score`, `draft-campaigns`, `mailing-list`, `report`, `calibrate`,
`run daily|weekly|monthly`, `schema`, `demo`, `serve`.
