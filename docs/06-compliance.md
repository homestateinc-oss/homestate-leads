# 6. Legal, privacy, and compliance safeguards

> This is an engineering summary of safeguards built into the platform, **not legal advice**.
> Have counsel licensed in MD, VA and DC review it before any phone/SMS marketing, contact-data
> purchase, or canvassing program starts. Several rules below changed recently.

## 6.1 What the system enforces in code (`homestate/compliance.py`)

| Safeguard | Implementation |
|---|---|
| No contact without an authorized source | Discovered properties have **no contact record**, so only mail (to "Current Resident") is possible. |
| Marketing calls/texts need **prior express written consent** | `consents.consent_type = express_written` with the exact disclosure text, timestamp, IP and user agent. Without it, phone/SMS marketing is blocked. |
| Transactional vs. marketing | A homeowner's own request allows contact about that request (`transactional`). It never implies marketing consent. |
| Calling windows by state | `config/territories.yaml` → MD 8 am-8 pm, VA/DC/default 8 am-9 pm (ET), max 3 attempts per 24h. |
| Opt-out everywhere | `/unsubscribe`, STOP in the assistant, staff action → `suppressions` + revokes consents. A phone opt-out covers calls and texts. |
| Marketing email | Policy is opt-in (stricter than CAN-SPAM). Requires a configured postal address and an unsubscribe link. |
| Campaign approval | `campaigns.status` must be `approved`/`active` for any marketing send. Approval is blocked while copy lint finds prohibited claims. |
| Prohibited claims lint | Blocks "insurance will pay/cover", "guaranteed approval/savings", "your roof is damaged", "free roof", "waive your deductible", and similar. |
| Canvassing | Blocked per jurisdiction until a solicitor/peddler license check is recorded. Respect "No Soliciting" signs. |
| Inferred ≠ verified | Evidence has `verified`; the UI shows "inferred". Storm copy says "inspection opportunity", never "damage". Only staff can enter inspection findings. |
| Audit trail | `contact_attempts` logs every gate decision; `stage_history` logs every pipeline move; consents are never deleted. |

## 6.2 Rules to confirm with counsel

| Area | Summary for engineers |
|---|---|
| **TCPA** (federal) | Marketing calls/texts using an autodialer, artificial or prerecorded voice need prior express written consent. Quiet hours 8 am-9 pm local. Honor revocation by any reasonable means. The FCC's 2023 "one-to-one consent" rule was vacated in court in 2025; the form still captures **seller-specific** consent, which satisfies either standard. |
| **TSR / National Do Not Call** | Telemarketing to numbers on the National DNC needs written permission or an established business relationship (inquiry: 3 months; purchase: 18 months). Keep an internal DNC list. Scrub against the registry at least every 31 days if cold calling. |
| **Maryland Stop the Spam Calls Act** (2023) | Consent requirements for automated calls/texts, calls only 8 am-8 pm, no more than 3 calls in 24 hours on the same subject, private right of action. Encoded in `calling_rules.MD`. |
| **Virginia Telephone Privacy Protection Act** | Calling hours, caller identification, honoring do-not-call requests. Recent amendments address text messages. Confirm current scope. |
| **CAN-SPAM** | Accurate headers/subjects, physical postal address, working opt-out honored within 10 business days. |
| **State privacy laws** | Virginia CDPA and the Maryland Online Data Privacy Act (MODPA, in force Oct 2025) apply above consumer-count thresholds. MODPA's thresholds are low and its data-minimization standard is strict. Publicly available government records are generally excluded, but inbound contact data isn't. Counsel should assess applicability as the database grows. |
| **Home improvement licensing in ads** | Maryland requires the **MHIC license number** in advertising. Virginia DPOR and DC licensing rules apply to contracts and ads. Campaign drafts list required disclosures per state. |
| **Insurance-related conduct** | Contractors can't act as public adjusters without a license and shouldn't offer to waive or rebate deductibles. The assistant and ad copy never promise coverage. |
| **Platform terms** | Google Ads, Meta (housing-related ads may fall under special ad category limits), Nextdoor, marketplaces: no scraping of logged-in or restricted content, no CAPTCHA bypass. |
| **Data licensing** | Store provider name and license terms with each import. Some licenses forbid marketing use or resale. |
| **Retention** | Suggested default: delete unconverted discovered records' evidence after 24 months, keep consent and opt-out records for at least 5 years (statute of limitations), honor deletion requests within 45 days. |

## 6.3 Human approval required for

New outbound campaigns · enabling any SMS/voice program · buying contact data · changes to scoring weights · door-to-door programs in a new jurisdiction · any message mentioning insurance.
