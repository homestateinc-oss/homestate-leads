# 2. Data sources by county and access assessment

**Read this first.** County GIS endpoints and dataset IDs change without notice. Every URL in
`config/sources.yaml` is marked `to_verify` until `homestate sources` probes it from production and
confirms the field map. The build environment for this MVP could not reach the county servers, so
none of the parcel or permit endpoints below has been probed yet. The connectors are written
against each portal's standard API (ArcGIS REST or Socrata) and tested with fixtures.

Rules for every source: use official APIs or bulk downloads, identify the client, respect rate
limits and terms, never bypass logins/CAPTCHAs, and record the source URL and collection date on every fact.

## 2.1 Tier 1 counties

| Need | Montgomery County, MD | Howard County, MD | Fairfax County, VA | Arlington County, VA |
|---|---|---|---|---|
| **Parcels + building facts** | **MD SDAT via MD iMAP** (statewide ArcGIS layer): account ID, address, year built, structure sq ft, land use, residential type, **owner-occupancy indicator**, last transfer date. Free. | Same statewide SDAT layer (`JURSCODE=HOWA`). | **Fairfax County Tax Administration real estate data** (county open data portal: parcels, dwelling data with year built and living area, sales). Free. | **Arlington County real estate assessment data** (county open data / GIS: RPC parcel, year built, property class, sales). Free. |
| **Owner occupancy** | SDAT owner-occupancy (homestead) indicator: strong public signal. | Same. | Not a direct flag. Infer from mailing address = site address (record as *inferred*). | Same as Fairfax. |
| **Building permits** | **dataMontgomery** (Socrata) DPS permit datasets. | Howard County open data / DILP permit records (ArcGIS Hub). Coverage to verify. | Fairfax **PLUS** permit system. Public search, but bulk access via open data is limited; request a bulk export or use a licensed permit dataset. | Arlington permit data via open data portal / Arlington permit system. To verify. |
| **Is re-roofing permitted?** | Confirm with DPS. If re-roofing a house is permit-exempt, a missing permit proves nothing. | Confirm with DILP. | Virginia USBC: confirm whether roof-covering replacement on single-family homes needs a permit. | Same as Fairfax (USBC). |
| **Storm data** | NOAA SPC reports, NWS LWX warnings, NCEI Storm Events. | Same. | Same. | Same. |
| **Neighborhood stats** | Census ACS 5-yr (tract). | Same. | Same. | Same. |
| **Geocoding** | SDAT points include coordinates. | Same. | Parcel centroids from GIS. | Parcel centroids from GIS. |

Set `reroof_permit_required: true` in `config/territories.yaml` for a county only after confirming
its rule. Until then the scorer treats "no roof permit found" as uninformative (the conservative default).

## 2.2 Tier 2 and DC

| Area | Parcels | Permits | Notes |
|---|---|---|---|
| Prince George's, Frederick, Anne Arundel, Carroll (MD) | Same statewide SDAT layer (`PRIN`, `FRED`, `ANNE`, `CARR`). Ready once Tier 1 works. | County portals vary; PG County has open data permits. | MD statewide data makes MD expansion cheap. |
| Loudoun, Prince William (VA) | County GIS/open data portals (Loudoun publishes parcels and assessments). | Varies by county. | Adapter needed per county (`adapter: null` today). |
| Alexandria, Falls Church, Fairfax City (VA) | City open data / assessment search. | City permit systems. | Small. A licensed nationwide provider may be cheaper than three adapters. |
| Washington, DC | **Open Data DC**: CAMA Residential (AYB/EYB year built, GBA), address points, owner-occupancy via homestead deduction in ITS data. | **Open Data DC building permits** (yearly layers). | Best permit data in the region. DOB permit types identify roofing work. |

## 2.3 Weather intelligence

| Source | What | Verified? | Lag | Use |
|---|---|---|---|---|
| NOAA **SPC storm reports** (`spc.noaa.gov/climo/reports/YYMMDD_rpts_filtered_{hail,wind,torn}.csv`) | Point reports: hail size, wind speed, location, comments | Preliminary ground reports (spotters, NWS) | Same/next day | `storm_verified` evidence within 3 mi. Implemented. |
| **NWS API** (`api.weather.gov/alerts`) | Warning polygons with max hail/wind parameters | No: forecast/warning | Real time | `storm_unverified` (heavily discounted). Implemented. |
| NOAA **NCEI Storm Events** (bulk CSV) | Finalized events with damage notes | Yes (quality-controlled) | ~75-120 days | Historical backfill and "storm in last 18 months" checks. Phase 2. |
| NOAA **MRMS MESH** (radar hail size grids) | Gridded maximum estimated hail size | Radar estimate | Hours | Swath polygons. Phase 5 or a commercial hail provider. |
| Commercial hail data (e.g., HailTrace, Interactive Hail Maps, HailWatch) | Verified swaths at address level | Vendor-verified | Hours | Optional paid upgrade. Requires license. |

## 2.4 Search, competitor, and intent data

| Need | Recommended source | Access |
|---|---|---|
| Keyword volume, CPC, competition by county | Google Ads **Keyword Planner** (via Google Ads API with an active account) | Requires Google Ads account + developer token. |
| Search trends / seasonality | Google Trends (manual or the official Trends API where available) | Free/limited. |
| Your own search performance | Google Search Console + Google Business Profile APIs | Free with property verification. |
| Competitor rankings & ads | SEO suites (Semrush/Ahrefs) APIs; Google Ads Transparency Center (manual) | Paid. Read public data only. |
| Competitor reviews & ratings | Google Places API (Place Details: rating, review count) | Paid per call. Store aggregates, not reviewer identities. |
| Active homeowner requests | **Your own inbound channels** (forms, assistant, calls, LSA), referrals, and platforms you partner with (Angi, Thumbtack, Houzz, Nextdoor ads) | Through each platform's lead API/partner program. Do not scrape community groups or marketplaces whose terms forbid it. |

## 2.5 Licensed property data providers (optional, for scale)

| Provider type | Examples | Adds | Notes |
|---|---|---|---|
| Parcel aggregators | Regrid, ReportAll | Uniform nationwide parcels, owner/mailing address, building footprints | One schema for all VA jurisdictions. Annual or API license. |
| Property intelligence | ATTOM, Cotality (CoreLogic), First American DataTree | Year built, sales, permits (aggregated), mortgage, some roof-age estimates | Quote-based. Check license terms for marketing use. |
| Aerial roof condition | Nearmap, EagleView, Cape Analytics, Zesty.ai | Imagery-derived roof condition, material, age estimates | The strongest *non-intent* signal. Ingest as `inspection_finding`-like evidence with source `vendor:*`, not staff-verified. |
| Contact append | Licensed data brokers | Phone/email for owners | Use only with a lawful basis. Contact data stays `marketing: blocked` until consent exists. Scrub DNC. |

Import licensed exports with `homestate import-csv FILE "Provider name"` (columns are in `ingest.CSV_FIELDS`).
