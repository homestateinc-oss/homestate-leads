# 4. Lead scoring methodology

Implementation: `homestate/scoring.py`. Weights: `config/scoring.yaml`. Every score is stored with a
factor-by-factor explanation that cites evidence IDs, shown on each lead page.

## 4.1 Roof score (0-100)

| Factor | Max | How it's computed |
|---|---|---|
| Roof age | 40 | From the latest **roof permit** if one exists (verified). Otherwise from **construction year** (inferred) × 0.7, or × 0.9 when a full permit history was checked *and* the county requires permits for re-roofing. Points ramp from 12 years to full at 25 years. |
| Storm exposure | 25 | Best storm within 3 mi in the last 540 days. Hail ≥1.75" = full, ≥1.0" = 75%. Wind ≥75 mph or tornado = full, ≥58 mph = 60%. Unverified warnings × 0.35. |
| Active intent | 30 | Inbound request for this service = full. Referral 75%. Public request 65% (lower if unverified). Request for a different service = cross-sell credit only. Staff inspection finding: failing 100%, poor 85%. |
| Property fit | 10 | Single-family 6 / townhouse 4 / condo or multi 1; owner-occupied +3 (rental +2); ≥1,500 sq ft +1. |
| Life event | 5 | Purchased ≤18 months ago full, ≤36 months 40%. |
| Renovation | 5 | Non-roof renovation permit in the last 3 years (owner investing in the home). |
| Recent replacement | −45 | Roof permit within the last 10 years. |

## 4.2 Gutter score (0-100)

Same structure: age (35, ramp 15→25 yrs, from a gutter permit or construction year), storm (10),
intent (30, gutter or "both" requests), property fit (10), life event (5), **bundle** (15: roof
score ≥75 full, ≥60 two-thirds, ≥40 one-third, because gutters are usually replaced with the roof),
recent gutter replacement −40.

**Overall score** = max(roof, gutter). A lead with both ≥60 is labeled
"Potential roof and gutter replacement" and sorted with the bundle in mind.

## 4.3 Guardrails (applied after summing)

| Rule | Effect |
|---|---|
| Age-only evidence (no intent, no verified storm, no permit-verified age, no recent sale) | **Capped at 59** (long-term marketing at most). |
| Unverified storm (warning area) without intent or a verified storm | **Capped at 59**. |
| No active intent and no verified storm, but corroborating public records | **Capped at 74**. |
| No active intent at all | **Capped at 89**. 90+ requires the homeowner (or staff inspection) to be involved. |
| Active inbound request for this service | **Floor of 82** (+8 if they report a leak or storm damage). Referral floor 78. Staff finding of poor/failing floor 85. Public request floor 65. |

Purchase intent outranks property characteristics, and inference never outranks verification.

## 4.4 Classifications and categories

| Score | Class |
|---|---|
| 90-100 | Highest priority |
| 75-89 | Strong opportunity |
| 60-74 | Moderate opportunity |
| 40-59 | Long-term marketing |
| <40 | Low priority |

Categories: Potential roof / gutter / roof and gutter replacement (≥60), Storm-related inspection
opportunity (verified storm nearby), Active roofing / gutter inquiry, New homeowner opportunity (≤18
months), Unknown condition / requires inspection (no staff inspection yet).

**Confidence**: high = active intent + (permit-verified roof age or verified storm); medium = intent,
verified storm, or a roof permit; low = everything else.

## 4.5 Learning from outcomes (without learning wrong things)

`homestate calibrate` (and the monthly report) uses **only closed leads** (Job won / Job lost) and
staff-entered inspection findings. It reports win rate by score band and by factor (lift vs. base
rate, n ≥ 20) and **recommends** weight changes. A person edits `config/scoring.yaml`, and the
`scoring_version` on each lead records which weights produced it. Inferred data (construction-year
roof age, unverified storms) is never used as a training label.

## 4.6 Worked examples (from the test suite)

| Situation | Roof | Why |
|---|---|---|
| 1970 owner-occupied single-family, nothing else | ≤59 | Age-only cap |
| Same + NWS warning only | ≤59 | Unverified storm cap |
| Same + verified 1.75" hail 1 mi away + bought 7 months ago | 60-89 | Strong, but never 90 without intent |
| Same + roof permit 4 years ago | <20 | Recent replacement penalty |
| Same + homeowner requested roof & gutters, reports a leak | ≥90 both | Intent floor + bundle |
| 2015 home, gutter-only request | gutter ≥82, roof <60 | Intent is service-specific |
