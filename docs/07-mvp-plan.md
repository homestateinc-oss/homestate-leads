# 7. Implementation roadmap and MVP status

## 7.1 What's built in this repository (v0.1)

| Phase | Item | Status |
|---|---|---|
| 1 Foundation | Architecture, models, Postgres DDL, territories config, scoring engine, dashboard, CRM pipeline | ✅ Built and tested |
| 1 | Public property connectors (MD SDAT via MD iMAP, Fairfax, Arlington, DC CAMA) | ✅ Code. ⚠ Endpoints to verify (`homestate sources`) |
| 2 Intelligence | Permit ingestion + classifier; SPC storm reports; NWS alerts; storm matching; Census tract index | ✅ Code + tests. ⚠ Live runs need network + Census key |
| 2 | Dedup (parcel → normalized address), evidence provenance, source validation probe | ✅ |
| 2 | Search/keyword research, competitor analysis | 📄 Keyword plans in campaign drafts. API integrations are Phase 3 (need accounts) |
| 3 Marketing | Quote form with TCPA-style consent capture, landing pages per county × service, campaign drafts + approval, mailing-list export, neighborhood plans, consent/suppression management | ✅ |
| 3 | HubSpot sync, Google Ads API, Lob mail API | ⏳ Next (needs credentials) |
| 4 Automation | Daily/weekly/monthly jobs, n8n workflows, team notifications, AI booking assistant, reports | ✅ |
| 4 | Calendar booking (Google Calendar), SMS confirmations | ⏳ Next (needs credentials + counsel sign-off for SMS) |
| 5 Optimization | Outcome calibration (recommend-only) | ✅ Basic. Improves as jobs close |

## 7.2 Realistic MVP plan (first 8 weeks)

| Week | Goal | Owner action needed |
|---|---|---|
| 1 | Deploy app + Postgres; set admin password; add Census key; run `homestate sources`; fix any field-map mismatches | Hosting account, Census key |
| 1-2 | Confirm re-roof permit rules for the 4 Tier 1 counties; set `reroof_permit_required` | Call/email permit offices |
| 2 | Load Tier 1 parcels (~600-700k single-family/townhouse records); full permit pull where available; 18 months of storm history | — |
| 2-3 | Put `/quote` and `/l/...` pages on the company website (or link from it); connect the assistant widget; send notifications to Slack/email | Website access, MHIC/DPOR license numbers |
| 3 | Review and approve the 8 Google Search campaigns; connect conversion tracking | Google Ads account |
| 3-4 | First direct-mail drop to top 500-1,000 homes in the highest-index tracts and recent verified-storm areas | Mail vendor account, budget approval |
| 4-6 | Log every inspection finding and outcome in the CRM (this is what makes the system smarter) | Sales team habit |
| 6-8 | First calibration review; decide on paid data (aerial roof condition) based on close rates | Monthly review meeting |

## 7.3 Success metrics to track from day one

Inbound requests per week · cost per inbound request · inspection-set rate · inspection → estimate rate ·
close rate by score band · roof+gutter bundle rate · average job value · CAC by channel and county.
