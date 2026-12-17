# 5. Dashboard design and database schema

## 5.1 Dashboard (`/dashboard`, HTTP Basic auth)

| Section | Contents |
|---|---|
| KPI tiles | New leads today / week / month, qualified (60+), high priority (75+), active inquiries, awaiting validation, inspections scheduled, est. pipeline value, won revenue, avg project value, close rate, cost per qualified lead, CAC |
| Opportunity map | Properties scoring 40+ shaded by score band (one blue ramp, light → dark); storm-report rings (solid = verified, dashed = warning only); hover tooltip; click opens the lead |
| County table | Qualified, roof, gutter, combined, storm, won, revenue, with an inline bar per county |
| Top ZIP codes | Tracked, qualified, avg score |
| Highest-priority open opportunities | Score, categories, confidence |
| Pipeline & sources | Count per stage, leads / won / revenue per source or campaign |

Other pages: **Leads** (filter by county, score, stage, category, address/ZIP), **Lead detail**
(score explanations, evidence with source links, contact + consent records, live compliance verdict
per channel, pipeline update, staff inspection findings, stage history), **Storms**,
**Neighborhoods** (tract index + tactics), **Campaigns** (drafts + approval). Public pages:
`/quote`, `/chat`, `/l/{county_fips}/{roof|gutter|storm}`, `/unsubscribe`.

Marketing-ROI tiles show "—" until spend is recorded on campaigns (`campaigns.spend_to_date`), and
conversion metrics fill in as leads close.

## 5.2 Database schema

Source of truth: `homestate/db.py`. Postgres DDL: `db/schema.sql` (regenerate with `homestate schema`).

```mermaid
erDiagram
  territories ||--o{ properties : contains
  properties ||--o{ evidence : "supported by"
  properties ||--o| leads : "scored as"
  leads ||--o{ stage_history : tracks
  leads ||--o{ contacts : has
  contacts ||--o{ consents : grants
  leads ||--o{ contact_attempts : logs
  storm_events ||..o{ evidence : "linked via source_ref"
  tract_stats }o..|| territories : "county_fips"
  campaigns ||..o{ leads : "attributed by name"
```

| Table | Purpose | Key fields |
|---|---|---|
| `territories` | Counties/cities, tier, priority, ZIP overrides | fips, tier, priority_weight, active |
| `properties` | One row per property (deduplicated) | parcel_id + county (unique), address_key (normalized), class, year_built, sqft, occupancy + basis, owner_name_public, last_sale_date, last_roof/gutter_permit, lat/lon |
| `evidence` | Every fact with provenance | kind, summary, source_name, source_url, source_ref (unique per property+kind), observed_on, collected_at, verified, confidence |
| `leads` | Score + CRM state | roof/gutter/overall score, classification, categories, confidence, explanation (JSON), stage, source, campaign, assigned_to, follow_up_date, notes, estimated/actual value |
| `stage_history` | Audit trail of pipeline moves | from, to, at, by, note |
| `contacts` | Contact details only from authorized sources | name, phone (E.164), email, source, obtained_at |
| `consents` | Immutable consent records | channel, purpose, consent_type, exact disclosure text, capture source, IP/UA, revoked_at |
| `suppressions` | Opt-outs, internal/national DNC, legal holds | channel, value, reason |
| `contact_attempts` | Every outbound decision and outcome | channel, purpose, allowed, reasons |
| `storm_events` | SPC/NWS/NCEI events | date, type, magnitude, lat/lon, verified, severe, source |
| `tract_stats` | ACS neighborhood statistics + index | median year built, owner-occupied rate, single-family share, value, area_score |
| `campaigns` | Drafts → approved → active | channel, service, county, status, content (JSON), budget, spend, approved_by/at |
| `job_runs` | Workflow history | job, started/finished, ok, per-step summary |
