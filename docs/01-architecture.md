# 1. Technical architecture, AI agents, and workflows

## 1.1 System overview

```mermaid
flowchart LR
  subgraph Sources["Public & licensed sources"]
    SDAT["MD SDAT parcels<br/>(MD iMAP ArcGIS)"]
    VAGIS["Fairfax / Arlington<br/>county GIS"]
    DCOD["Open Data DC<br/>CAMA + permits"]
    PERM["Permit portals<br/>(Socrata / ArcGIS)"]
    SPC["NOAA SPC storm reports"]
    NWS["NWS alerts API"]
    ACS["Census ACS 5-yr"]
    LIC["Licensed providers<br/>(CSV / API)"]
  end
  subgraph Inbound["Inbound channels"]
    FORM["Quote form + landing pages"]
    BOT["AI booking assistant"]
    PHONE["Calls / referrals (logged)"]
  end
  subgraph Core["HomeState platform (Python)"]
    ING["Ingestion connectors<br/>homestate/sources, ingest.py"]
    DEDUP["Address normalization<br/>+ parcel dedup"]
    EVID[("Evidence store<br/>source, date, verified")]
    SCORE["Scoring engine<br/>caps + explanations"]
    GATE["Compliance gate<br/>consent · DNC · hours · approvals"]
    MKT["Marketing engine<br/>campaign drafts, mail lists"]
    REP["Reports + calibration"]
    DB[("PostgreSQL / Supabase<br/>SQLite for MVP")]
  end
  subgraph People["People"]
    DASH["Dashboard + CRM"]
    SALES["Sales team"]
    ADMIN["Approver (owner/manager)"]
  end
  Sources --> ING --> DEDUP --> EVID --> SCORE --> DB
  Inbound --> GATE
  FORM & BOT & PHONE --> DEDUP
  DB --> DASH --> SALES
  DB --> MKT -->|drafts| ADMIN -->|approve| GATE
  GATE -->|allowed only| OUT["Mail · email · SMS · calls · ads"]
  DB --> REP --> ADMIN
  SALES -->|won/lost, inspection findings| DB -->|closed outcomes only| REP -->|weight recommendations| ADMIN
```

Key design decisions:

| Decision | Why |
|---|---|
| **Evidence-first data model.** Every fact is an `evidence` row with source name, URL, source id, observed date, collected date, `verified` flag and confidence. | Satisfies "source attribution for every lead", lets the UI separate verified facts from inferences, and lets scoring be re-run whenever weights change. |
| **Deterministic scoring, LLM only for extraction.** | Scores have to be explainable and auditable. An LLM is used where it's strong (turning a homeowner's free text into fields), never to invent property conditions. |
| **Ownership ≠ contact ≠ permission.** `properties.owner_name_public`, `contacts`, and `consents` are separate tables. | A public phone number doesn't authorize marketing. The gate checks `consents` + `suppressions`, never the mere presence of a number. |
| **Drafts, not launches.** Campaigns are created in `draft`. Only a person can approve them, and approval is blocked while copy contains prohibited claims. | Meets "human approval for new outbound campaigns". |
| **Config, not code, for territories, weights, and calling rules** (`config/*.yaml`). | Lets the administrator adjust county priority, ZIPs, scoring weights and state calling windows without a deploy. |
| **SQLite → Postgres with the same models** (SQLAlchemy). `homestate schema` emits Postgres DDL for Supabase. | Cheap MVP, no rewrite to scale. |

## 1.2 AI agents and their responsibilities

The "agents" are scheduled, bounded workers. Each has explicit inputs, outputs and limits. None can contact a person or spend money without passing the compliance gate and a human approval.

| Agent | Code | Runs | Does | Never does |
|---|---|---|---|---|
| **Property Intelligence** | `ingest.ingest_parcels`, `import_properties_csv` | Monthly (Tier 1), on demand | Pulls single-family parcels, year built, size, owner-occupancy flag, last transfer; dedups by parcel ID and normalized address. | Treats owner names as contact data. |
| **Permit Intelligence** | `ingest.ingest_permits` | Daily (last 7 days), monthly full | Classifies permits as roof / gutter / renovation / new construction; sets `last_roof_permit`; records new-build properties. | Treats "no permit" as evidence where re-roofing is permit-exempt (`reroof_permit_required`). |
| **Storm Intelligence** | `sources.storms`, `leads.match_storms_to_properties` | Daily | Loads SPC ground reports (hail size, wind speed) and NWS warnings; links properties within 3 mi; produces storm-event reports with ZIPs and a recommended inspection territory. | Says any home is damaged. Unverified warnings are capped and labeled. |
| **Neighborhood Analyst** | `sources.census`, `marketing.neighborhood_plans` | Monthly | Tract-level index (housing age, single-family share, owner occupancy, density) → neighborhood tactics. | Uses protected-class demographics. Only housing variables are pulled. |
| **Scoring Engine** | `scoring.py` | After every ingest | 0-100 roof and gutter scores, classification, categories, confidence, factor-by-factor explanation. | Lets age alone or an unverified storm produce a high score (caps). |
| **Marketing Strategist** | `marketing.py` | Weekly | Drafts Google Search campaigns per county × service (keywords, negatives, ads, landing page), storm campaigns, mail lists, neighborhood plans. | Launches anything. Campaigns start as `draft`, and lint blocks prohibited claims. |
| **Inbound Sales Assistant** | `agent/sales.py`, `/chat`, `/api/agent` | Real time | Qualifies (service, address, roof age, leaks/storm, preferred time, name, contact), captures optional SMS consent with full disclosure, creates the CRM record, notifies the team. Uses Claude only to extract fields. | Promises insurance outcomes, prices or damage findings. Every sentence it says is a fixed template. Insurance and pricing questions go to staff. |
| **Compliance Officer** | `compliance.py` | Before every outbound action | Checks consent type per channel/purpose, suppression lists, state calling windows, 24-hour frequency caps, campaign approval, canvassing license status. Logs every decision. | Can be bypassed. The UI shows its verdict on every lead. |
| **Analyst / Reporter** | `reports.py`, `jobs.py` | Daily / weekly / monthly | KPIs, county/ZIP rankings, source ROI, budget recommendation, calibration against won/lost outcomes. | Auto-changes weights. It recommends changes, and a person edits `config/scoring.yaml`. |

### Optional extension: research agent on Claude Managed Agents

For open-ended research that doesn't fit a fixed connector (reading competitor sites, finding new county datasets, summarizing public forum requests on platforms whose terms allow it), add a **Claude Managed Agent** with web search/fetch, restricted to an allowlist of domains. Its output feeds `evidence` only as `public_request` or research notes with `verified=false`, so it can raise attention but cannot create a high-confidence lead by itself. This is Phase 2+ and needs an Anthropic API key. See `docs/08-deployment-and-integrations.md`.

## 1.3 Automation workflows

### Daily (06:15 ET): `homestate run daily` / n8n `workflows/n8n/daily.json`

```mermaid
flowchart TD
  A[Sync territories config] --> B[Pull yesterday's SPC hail/wind/tornado reports]
  B --> C[Pull last 7 days of permits per county source]
  C --> D[Match storms to properties within 3 mi]
  D --> E[Rescore every property]
  E --> F[Dedup is enforced on write: parcel ID, then normalized address]
  F --> G[Write daily report exports/reports/daily-YYYY-MM-DD.md]
  G --> H{New leads scoring 75+?}
  H -- yes --> I[Notify sales team: Slack / email]
  H -- no --> J[Done; JobRun row records per-step results]
```

### Weekly (Mon 07:30 ET)
Campaign drafts per Tier 1 county × service → storm report (7 days) → weekly report (county trends, top ZIPs, source performance, budget recommendation) → humans approve campaigns in `/campaigns`.

### Monthly (1st, 03:00 ET)
Census ACS refresh for all territories → Tier 1 parcel refresh → rescoring → monthly report with calibration (win rate by score band and by factor; recommendations only).

### Inbound lead flow (real time)

```mermaid
sequenceDiagram
  participant H as Homeowner
  participant W as Quote form / AI assistant
  participant P as Platform
  participant G as Compliance gate
  participant S as Sales team
  H->>W: Requests inspection (service, address, contact)
  W->>W: Optional marketing-consent checkbox / YES with full disclosure text
  W->>P: create_inbound_lead()
  P->>P: Upsert property (dedup), add inbound_inquiry evidence, rescore (floor 82+)
  P->>P: Store contact + transactional consent (+ marketing consent only if given)
  P->>S: Notify: new request, score, preferred time
  S->>G: Confirm appointment by phone/SMS
  G-->>S: Allowed: transactional, within calling window
  S->>P: Stage → Inspection scheduled → Inspection completed (finding) → Estimate → Won/Lost
  P->>P: Outcome feeds monthly calibration
```
