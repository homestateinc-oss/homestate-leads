# 8. Deployment and integrations

## 8.1 Run locally

```bash
pip install -e ".[dev,ai]"
```

```bash
cp .env.example .env    # then set ADMIN_PASSWORD and COMPANY_* values
```

```bash
homestate init-db
```

```bash
homestate serve         # http://127.0.0.1:8000/dashboard
```

Explore with synthetic demo data (the database name must contain "demo"):

```bash
DATABASE_URL=sqlite:///demo.db homestate demo && DATABASE_URL=sqlite:///demo.db ADMIN_PASSWORD=demo homestate serve
```

Tests:

```bash
python -m pytest -q
```

## 8.2 Deploy (Docker + Postgres)

```bash
docker compose up -d --build     # app on :8000, Postgres, n8n on :5678
```

For a managed setup, use Render/Railway/Fly.io for the container and Supabase for Postgres. Set
`DATABASE_URL=postgresql+psycopg://...` (use Supabase's pooled connection string). Tables are created
on first start (`homestate init-db`). `db/schema.sql` is available if you'd rather apply DDL in the
Supabase SQL editor.

### Render (one-click, works from a phone)

`render.yaml` sets up the web app, a Postgres database and the daily/weekly/monthly jobs in Render's
Virginia region (about $7 web + $6 database + a few dollars of job runtime per month).

1. Sign in at render.com with GitHub and allow it to see `homestate-leads`.
2. **New > Blueprint**, pick the repo and the branch that has `render.yaml`.
3. Fill in the values it asks for (admin password, company name/address/phone/licenses, NWS contact,
   Census key; Anthropic key and Slack webhook are optional) and click **Apply**.
4. When the deploy turns green, open `https://<your-app>.onrender.com/dashboard` and sign in as `admin`.
   The homeowner pages are `/quote` and `/chat`.

Render's `postgres://` URL is converted to the psycopg driver automatically. Report files written by
the jobs are not kept between runs on Render; the data they produce stays in the database.

### After the first deploy

1. **Find leads:** open `/finder`, keep the Tier 1 counties ticked and press **Find leads**. It pulls property
   records, a year of permits and 90 days of storm reports, then scores every home. Large counties take a while;
   the page refreshes itself. Use **Test data sources** first: county data endpoints change, and any source marked
   "Problem" needs its URL or field names updated in `config/sources.yaml`.
2. **SEO:** open `/seo` and work through the setup checklist (custom domain, Search Console, Google Business
   Profile). Submit `/sitemap.xml` in Search Console. The public site is `/` plus one page per service per county,
   e.g. `/roofing/howard-county`, `/gutters/fairfax-county`, `/gutter-guards/...`, `/storm-damage-inspection/...`.
3. **Marketing:** `/marketing` makes tracked links and QR codes (yard signs, door hangers, mailers, ads), the
   direct-mail CSV, Google Ads drafts, storm campaign drafts, review requests and referral links.
   Optional tracking IDs (`GA4_MEASUREMENT_ID`, `GOOGLE_ADS_ID`, `GOOGLE_ADS_CONVERSION_LABEL`, `META_PIXEL_ID`,
   `GOOGLE_REVIEW_URL`, `GOOGLE_SITE_VERIFICATION`) go in Render → your service → Environment.

## 8.3 First data load (production)

```bash
homestate sources                          # probe county endpoints; fix config/sources.yaml if fields moved
```

```bash
homestate ingest-census                    # needs CENSUS_API_KEY
```

```bash
homestate ingest-parcels 24031 --limit 500 # Montgomery sample first; drop --limit when it looks right
```

```bash
homestate ingest-permits montgomery_permits
```

```bash
homestate ingest-storms --days 540
```

```bash
homestate score && homestate report weekly
```

Then import n8n workflows from `workflows/n8n/` (or install `workflows/crontab.example`).

## 8.4 Credentials and permissions checklist

| Integration | What to connect | Where it goes | Needed for |
|---|---|---|---|
| Admin login | `ADMIN_USER`, `ADMIN_PASSWORD` | `.env` | Dashboard, API, n8n basic auth |
| Company identity | `COMPANY_NAME`, `COMPANY_POSTAL_ADDRESS`, `COMPANY_PHONE`, MHIC / DPOR / DC license numbers | `.env`, landing page template | CAN-SPAM, ad licensing disclosures |
| US Census | Free API key (api.census.gov key signup) | `CENSUS_API_KEY` | Neighborhood index |
| NWS | Contact User-Agent string (no key) | `NWS_USER_AGENT` | Weather alerts |
| Socrata (optional) | App token for dataMontgomery | `SOCRATA_APP_TOKEN` | Higher permit API rate limits |
| Anthropic (optional) | API key (or `ant auth login` on a dev machine) | `ANTHROPIC_API_KEY` | AI field extraction in assistant; research agent |
| Slack (optional) | Incoming webhook URL | `SLACK_WEBHOOK_URL` | Team alerts |
| Email alerts | SMTP host/user/password | `SMTP_*`, `SALES_TEAM_EMAILS` | Team alerts |
| HubSpot (Phase 3) | Private app token with CRM objects scopes | `HUBSPOT_PRIVATE_APP_TOKEN` | Contact/deal sync |
| Google Calendar (Phase 4) | Service account JSON + shared calendar ID | `GOOGLE_*` | Inspection booking |
| Google Ads (Phase 3) | Ads account, developer token, OAuth client | n8n / separate service | Campaign upload, Keyword Planner, conversions |
| Google Business Profile | Verified profile + API access | n8n | Reviews, posts |
| Twilio (Phase 4, after counsel) | Account SID/token, 10DLC brand + campaign registration | n8n | Appointment texts, consented marketing |
| Lob / PostGrid | API key | n8n | Direct mail drops |
| National DNC | SAN from telemarketing.donotcall.gov | Suppression import | Any cold telemarketing (not planned for MVP) |

## 8.5 Using Claude in the assistant

With `ANTHROPIC_API_KEY` set, the assistant calls Claude (`claude-opus-5-5`, low effort, structured
JSON output, server-side refusal fallback) **only** when the rule-based parser can't read an answer.
Everything the assistant *says* stays a fixed template, so model output can't create claims.
Unset the key to run fully rule-based.

## Chat bubble on your existing website

The app serves a chat bubble at `/widget.js`. Paste one line, site-wide, into your website builder's custom-code setting (before `</body>`):

```html
<script src="https://YOUR-APP-ADDRESS/widget.js" async></script>
```

- Marketing → **Website chat bubble** has this line with your real address, a copy button and a preview.
- Optional attributes: `data-color`, `data-label`, `data-position="left"`, `data-open-after="20"`.
- Conversations become leads tagged `website/chat_widget/<your site>`. If GA4, Google Ads or a Meta Pixel is on your site, the bubble also reports a `generate_lead` / `Lead` event to it.
- The chat loads only when a visitor opens the bubble, so it doesn't slow your site down.
