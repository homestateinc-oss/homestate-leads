# 3. Technology stack and monthly operating costs

## 3.1 Recommended stack

| Layer | MVP choice (built) | Scale-up choice | Why / trade-offs |
|---|---|---|---|
| Language | Python 3.11+ | Same | Best ecosystem for GIS, data and scoring. |
| Database | SQLite | **PostgreSQL on Supabase** (+PostGIS later) | Same SQLAlchemy models; `homestate schema` emits Postgres DDL. Supabase adds auth, backups and row-level security. |
| Web / dashboard | FastAPI + Jinja templates + Leaflet map | Same, or a React front end on the same API | No build step, fast to change. |
| Scheduler / automation | cron or **n8n** (workflows included) | n8n (self-hosted) or Make | n8n self-hosted is cheap and keeps data in-house. Make is easier but bills per operation. |
| AI | Claude API (`claude-opus-5-5`) for field extraction in the assistant. Optional | Claude Managed Agents for open-ended research | The LLM never decides scores or makes claims. Every scoring step is deterministic and auditable. |
| CRM | Built-in pipeline | **HubSpot** sync (Phase 3) | Built-in CRM is enough for <5 reps. Sync to HubSpot when the team needs sequences and mobile apps. |
| Maps / geocoding | Parcel coordinates from county GIS. Census geocoder (free) for inbound addresses | Google Maps Platform for autocomplete on forms | Avoid paying to geocode data that already has coordinates. |
| SMS / voice | Not enabled (consent infrastructure built) | Twilio (10DLC registered) or a contractor-focused platform | Turn on only after counsel review. |
| Email | SMTP for team alerts | Postmark/SendGrid for transactional, and an ESP with list management for marketing | Separate transactional and marketing streams. |
| Direct mail | CSV export | Lob or PostGrid API | API mailers can trigger from storm events after approval. |
| Hosting | Single container (Dockerfile) | Render / Railway / Fly.io + Supabase | ~$7-25/mo app tier is enough for the MVP. |

## 3.2 Monthly operating cost estimate

Prices are approximate as of late 2026 and must be confirmed with each vendor. Advertising spend is a business choice, so it's listed separately.

| Item | MVP (Phase 1-2) | Growth (Phase 3-4) | Notes |
|---|---|---|---|
| App hosting | $7-25 | $25-75 | Render/Railway/Fly small instance. |
| Database | $0 (SQLite) | $25 | Supabase Pro. |
| n8n | $0-10 (self-host) | $20-50 | Or n8n Cloud. |
| Public data (SDAT, county GIS, NOAA, NWS, Census) | $0 | $0 | Free. Census needs a free key. |
| Claude API (assistant extraction) | $5-30 | $30-150 | Only called when rules can't parse an answer. Opus 5.5 is $4 / $20 per million input/output tokens. |
| Licensed parcel data (Regrid-type) | $0 | ~$100-500 | Quote-based. Mainly for VA cities. |
| Aerial roof-condition data | $0 | $500-3,000+ | Quote-based. The highest-value paid upgrade once inbound volume is proven. |
| Commercial hail swaths | $0 | $100-300 | Optional. |
| HubSpot | $0 | $20-100/seat | Starter vs Professional. |
| SMS (Twilio) | $0 | $20-100 | Per-message fees plus 10DLC brand/campaign registration. |
| National DNC Registry access | $0 | ~$0-200/yr | First 5 area codes are free. The DC metro uses 202, 240, 301, 410, 443, 571, 703. |
| Direct mail | $0.60-1.10 per postcard | Same | 500-2,000 targeted pieces/mo is ~$300-2,200. |
| **Platform subtotal (excl. ads & mail)** | **≈ $15-90 / mo** | **≈ $850-4,500 / mo** | |
| Google Ads (8 county × service campaigns) | $3,000-8,000 | Scale with CAC | DC-metro roofing CPCs are commonly $20-60+. Validate in Keyword Planner. |
| Meta ads (storm + brand) | $500-1,500 | | |

## 3.3 Limitations to plan around

- **Re-roof permits are often not required**, so permit history alone can't establish roof age in many jurisdictions. Aerial roof-condition data or inspections close this gap.
- **Owner occupancy** is a reliable public flag in Maryland (SDAT). In Virginia it's inferred from mailing address, and the system labels it as inferred.
- **Storm reports are points, not swaths.** A 3-mile radius around a report is a marketing territory, not a damage footprint.
- **Search intent is area-level.** Keyword data shows demand by geography, not which household searched. Individual intent comes only from people who contact you.
