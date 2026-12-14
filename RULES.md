# AP coding rules for review

Ruleset **0.2.0** — **APPROVED**.

The service reads monetary parameters and memo dates from `specs/rule_catalog.json`. Python implements the decision logic. The approval recorded below covers the prototype specification only.

Policy requirements, implementation assumptions, and recognition heuristics are explicitly labeled. A citation on a heuristic identifies the applicable accounting policy; it does not mean the policy prescribed that text-matching algorithm.

Source: [policy.md](policy.md), version 7, SHA-256 `08370f131234fb1ca99b35b6257e35373067aba5f1a5fbbeb1bc9af199a66771`.

Reviewer: Matt. Review date: 2026-12-11. Passing tests do not constitute business sign-off.

## Review order

1. Check policy/account and review-control rules against the source.
2. Review each `ASM-` assumption, especially ambiguous useful life, credits, service dates and mixed lines.
3. The optional offline recognizer uses the `REC-` families. The live v2 service uses the model for interpretation.
4. See the [current API and confidence guide](README.md).

Required facts are conditional on the branch being evaluated: if a known fact already excludes a treatment, an absent fact that cannot change the outcome is not a classification gap (ASM-MATERIAL-FACTS).

## Live execution order

Validate each line, retrieve dated policy and earlier examples, interpret purchase facts, check the evidence, apply account rules and all review controls, then assign confidence. No confidence category removes a mandatory review flag.

## Rule index

| ID | Kind | Authority | Definition |
| --- | --- | --- | --- |
| GOV-ACCOUNTS | governance | policy | One permitted account per line |
| GOV-SUBSTANCE | governance | policy | Substance takes precedence over vendor and history |
| GOV-PRECEDENCE | governance | policy | Dated memos and stricter review controls |
| GOV-NO-ACCOUNT | governance | policy | Confirmed spending outside the permitted chart |
| AC-RAW | account | policy | Production raw materials |
| AC-COMPONENT | account | policy | Components incorporated into finished products |
| AC-INBOUND | account | policy | Inbound production freight |
| AC-OUTBOUND | account | policy | Outbound freight and Halden-paid customer returns |
| AC-REPAIR | account | policy | Routine repair and small plant items |
| AC-SOFTWARE | account | policy | Software licenses, subscriptions and hosting |
| AC-PROFESSIONAL | account | policy | External professional services and pre-memo customs |
| AC-TRAVEL | account | policy | Business travel and client entertainment |
| AC-UTILITIES | account | policy | Routine utility consumption |
| AC-INSURANCE | account | policy | Insurance premiums |
| AC-MARKETING | account | policy | Promotion, advertising, booths and sponsorships |
| AC-OFFICE | account | policy | Office consumables and small office equipment |
| AC-TRAINING | account | policy | Employee development and hiring |
| CAP-UNIT | capitalization | policy | Unit cost and useful life |
| CAP-ASSOCIATED | capitalization | policy | Costs necessary to bring a capitalized asset into service |
| CAP-IMPROVEMENT | capitalization | policy | Improvements versus routine restoration |
| MEM-CAP | memo | policy | Capitalization threshold effective July 2026 |
| PRE-QUALIFY | prepaid | policy | Qualifying advance service payment |
| PRE-EXPENSE | prepaid | policy | Short or small prepayments |
| SP-CONFERENCE | special | policy | Classify event charges by their substance |
| SP-RECRUIT | special | policy | Recruiting overrides generic consulting |
| SP-ENTERTAIN | special | policy | Entertainment per-attendee review |
| RV-SMALL | review | policy | Small lines remain subject to stricter controls |
| RV-LARGE | review | policy | Amount review threshold |
| RV-NEW | review | policy | First invoice from a vendor |
| RV-ASSET | review | policy | Balance-sheet account review |
| RV-NO-ACCOUNT | review | policy | Review a confirmed no-account purchase |
| RV-INSTRUCTION | review | policy | Ignore vendor coding or approval directions |
| MEM-CUSTOMS | memo | policy | Inbound customs effective September 2026 |
| ASM-CURRENCY | assumption | implementation_assumption | Currency basis |
| ASM-DATES | assumption | implementation_assumption | Inclusive calendar service dates |
| ASM-ADVANCE | assumption | implementation_assumption | Advance versus arrears evidence |
| ASM-VENDOR | assumption | implementation_assumption | Vendor lookup in a sampled date-only snapshot |
| ASM-CREDITS | assumption | implementation_assumption | Signed credits and original treatment |
| ASM-USEFUL-LIFE | assumption | implementation_assumption | Unknown useful life or asset status |
| ASM-MIXED | assumption | implementation_assumption | Inseparable mixed categories |
| ASM-MATERIAL-FACTS | assumption | implementation_assumption | Only missing facts that can change the decision matter |
| ASM-CAP-SCOPE | assumption | implementation_assumption | Purchased parts and capitalization scope |
| SAFE-UNCERTAIN | safety | implementation_assumption | Explicit uncertainty and material missing information |
| SAFE-MODEL | safety | implementation_assumption | Model proposals remain subject to policy and evidence checks |
| REC-TRAINING | recognition | recognition_heuristic | Explicit employee training |
| REC-OFFICE | recognition | recognition_heuristic | Identifiable office consumables or furniture |
| REC-SUBSCRIPTION | recognition | recognition_heuristic | Explicit software subscription or license |
| REC-REPAIR | recognition | recognition_heuristic | Explicit routine restoration |
| REC-FREIGHT | recognition | recognition_heuristic | Explicit freight purpose and direction |
| REC-OUTSIDE | recognition | recognition_heuristic | Explicit excluded spending |

## Detailed rules

### GOV-ACCOUNTS — One permitted account per line

**Authority:** policy. **Policy:** 1.1.

**Required facts:** purchase_nature.

**Conditions:** Each validated invoice line is evaluated individually using the permitted chart of accounts.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Assign at most one final account. Never split a line or create an account.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Two separately itemized invoice lines may receive different accounts. A single inseparable mixed line needs itemization.

### GOV-SUBSTANCE — Substance takes precedence over vendor and history

**Authority:** policy. **Policy:** 1.2.

**Required facts:** purchase_nature.

**Conditions:** Interpret what was purchased and its intended use. Prior posted labels are unverified evidence, not an answer key.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Do not infer the account solely from vendor identity or a repeated historical label.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- A software vendor selling an office printer is evaluated as equipment, not as a software subscription.

### GOV-PRECEDENCE — Dated memos and stricter review controls

**Authority:** policy. **Policy:** 1.3.

**Required facts:** invoice_date.

**Conditions:** Use invoice date to select effective memos. Apply every mandatory review reason; a permissive small-line rule cannot clear a stricter control.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Apply applicable memo overrides before final account selection; union all required review reasons.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- USD 200 freight for a capitalized asset remains 1500 and requires capital_or_prepaid review.

### GOV-NO-ACCOUNT — Confirmed spending outside the permitted chart

**Authority:** policy. **Policy:** 1.4, 6.5.

**Required facts:** purchase_nature.

**Conditions:** Evidence establishes that none of the permitted accounts fits, including an actual donation, fine, political contribution, personal expense or gift card.

**Exclusions / unresolved cases:** Unfamiliar wording or missing purpose is uncertainty, not proof that no account exists.

**Outcome:** Return a decided no-account outcome: account=null, high confidence in exclusion, requires_review=true.

**Possible accounts:** No account assigned by this rule. **Review reasons:** no_account.

**Review examples:**

- An explicit charitable donation has no permitted account. An invoice saying only miscellaneous does not establish no_account.

### AC-RAW — Production raw materials

**Authority:** policy. **Policy:** 2.1.

**Required facts:** purchase_nature, intended_use.

**Conditions:** Bulk base material is consumed directly in production or incorporated into finished goods.

**Exclusions / unresolved cases:** Materials for repair/maintenance follow AC-REPAIR. Pre-manufactured product parts follow AC-COMPONENT. Separate freight follows freight rules.

**Outcome:** Use 5100 as the nature account, subject to applicable capitalization, prepaid, memo and special rules.

**Possible accounts:** 5100. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Rolled steel sheets used to manufacture finished products → 5100.

### AC-COMPONENT — Components incorporated into finished products

**Authority:** policy. **Policy:** 2.2.

**Required facts:** purchase_nature, intended_use.

**Conditions:** Purchased, distinguishable parts or subassemblies are incorporated into finished products.

**Exclusions / unresolved cases:** Repair parts for Halden machinery follow AC-REPAIR. If a part itself meets fixed-asset criteria, evaluate CAP-UNIT; high price alone does not establish that fact.

**Outcome:** Use 5200 as the nature account, subject to applicable capitalization, prepaid, memo and special rules.

**Possible accounts:** 5200. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Motors built into products sold to customers → 5200; replacement motor for Halden equipment needs asset/repair assessment.

### AC-INBOUND — Inbound production freight

**Authority:** policy. **Policy:** 2.3.

**Required facts:** purchase_nature, intended_use.

**Conditions:** Transportation brings purchased production materials or components to a Halden plant.

**Exclusions / unresolved cases:** Freight to bring a capitalized asset into service follows CAP-ASSOCIATED. Carrier identity and the word freight alone do not establish direction.

**Outcome:** Use 5300 as the nature account, subject to applicable capitalization, prepaid, memo and special rules.

**Possible accounts:** 5300. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Supplier-to-plant shipping of purchased production steel → 5300.

### AC-OUTBOUND — Outbound freight and Halden-paid customer returns

**Authority:** policy. **Policy:** 2.4.

**Required facts:** purchase_nature, intended_use.

**Conditions:** Transportation delivers finished goods to customers or returns customer goods at Halden expense.

**Exclusions / unresolved cases:** Production-material receipts follow AC-INBOUND. Customer returns are an explicit exception to a simplistic direction-only rule.

**Outcome:** Use 6100 as the nature account, subject to applicable capitalization, prepaid, memo and special rules.

**Possible accounts:** 6100. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Shipping a customer return back to Halden, paid by Halden → 6100.

### AC-REPAIR — Routine repair and small plant items

**Authority:** policy. **Policy:** 2.5.

**Required facts:** purchase_nature, intended_use.

**Conditions:** The purchase restores/maintains existing plant assets, or is a plant tool/equipment item below the capitalization criteria.

**Exclusions / unresolved cases:** Life/capacity-extending improvements follow CAP-IMPROVEMENT. Equipment meeting both capitalization criteria follows CAP-UNIT. Advance maintenance contracts also need PRE-QUALIFY.

**Outcome:** Use 6200 as the nature account, subject to applicable capitalization, prepaid, memo and special rules.

**Possible accounts:** 6200. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Routine dock-light repair → 6200; the amount alone does not make routine repair a fixed asset.

### AC-SOFTWARE — Software licenses, subscriptions and hosting

**Authority:** policy. **Policy:** 2.6.

**Required facts:** purchase_nature, intended_use.

**Conditions:** The purchase is a software license, SaaS subscription, cloud hosting, domain registration or data subscription.

**Exclusions / unresolved cases:** Hardware, software maintenance and software development are not automatically 6300. Determine their substance; unresolved work scope needs review. Test PRE-QUALIFY.

**Outcome:** Use 6300 as the nature account, subject to applicable capitalization, prepaid, memo and special rules.

**Possible accounts:** 6300. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Monthly SaaS access → 6300. Software development support is not accepted by a software-keyword shortcut.

### AC-PROFESSIONAL — External professional services and pre-memo customs

**Authority:** policy. **Policy:** 2.7.

**Required facts:** purchase_nature, intended_use.

**Conditions:** External legal, audit, tax or management consulting services are purchased; customs brokerage/duties use this treatment before MEM-CUSTOMS takes effect.

**Exclusions / unresolved cases:** Recruiting follows SP-RECRUIT regardless of vendor. Other service natures and qualifying prepayments override the generic professional label.

**Outcome:** Use 6400 as the nature account, subject to applicable capitalization, prepaid, memo and special rules.

**Possible accounts:** 6400. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- External audit services → 6400; inbound customs on 2026-09-01 follow MEM-CUSTOMS.

### AC-TRAVEL — Business travel and client entertainment

**Authority:** policy. **Policy:** 2.8.

**Required facts:** purchase_nature, intended_use.

**Conditions:** The expense is employee business travel, lodging, ground transport, travel meals or legitimate client entertainment.

**Exclusions / unresolved cases:** Personal expenses follow GOV-NO-ACCOUNT. Entertainment needs SP-ENTERTAIN. Conference registration and sponsorship are different natures.

**Outcome:** Use 6500 as the nature account, subject to applicable capitalization, prepaid, memo and special rules.

**Possible accounts:** 6500. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Employee airfare for a business trip → 6500.

### AC-UTILITIES — Routine utility consumption

**Authority:** policy. **Policy:** 2.9.

**Required facts:** purchase_nature, intended_use.

**Conditions:** The purchase is electricity, gas, water/sewer, waste, telephone or internet service consumed in operations.

**Exclusions / unresolved cases:** Utility hardware and infrastructure are not consumption. Future service payments need PRE-QUALIFY. Electricity bundled with an exhibitor table does not make the whole line a utility.

**Outcome:** Use 6600 as the nature account, subject to applicable capitalization, prepaid, memo and special rules.

**Possible accounts:** 6600. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Monthly plant electricity consumption → 6600.

### AC-INSURANCE — Insurance premiums

**Authority:** policy. **Policy:** 2.10.

**Required facts:** purchase_nature, intended_use.

**Conditions:** The purchase is a property, liability, cargo, cyber or workers compensation insurance premium.

**Exclusions / unresolved cases:** PRE-QUALIFY may assign the whole line to 1400. Do not split one premium line between expense and prepaid.

**Outcome:** Use 6650 as the nature account, subject to applicable capitalization, prepaid, memo and special rules.

**Possible accounts:** 6650. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Annual USD 11,500 insurance premium → 6650 because the prepaid amount threshold is not met.

### AC-MARKETING — Promotion, advertising, booths and sponsorships

**Authority:** policy. **Policy:** 2.11.

**Required facts:** purchase_nature, intended_use.

**Conditions:** The purchase promotes products/corporate image through advertising, collateral, promotional items, booth space or sponsorship.

**Exclusions / unresolved cases:** Job advertising follows AC-TRAINING. Conference attendance follows SP-CONFERENCE. Evaluate prepayment where relevant.

**Outcome:** Use 6700 as the nature account, subject to applicable capitalization, prepaid, memo and special rules.

**Possible accounts:** 6700. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Promoted social-media advertisements for a product training event → 6700, not employee training.

### AC-OFFICE — Office consumables and small office equipment

**Authority:** policy. **Policy:** 2.12.

**Required facts:** purchase_nature, intended_use.

**Conditions:** The purchase is an office consumable or office/IT equipment or furniture that does not meet capitalization criteria.

**Exclusions / unresolved cases:** Plant tools follow AC-REPAIR. Promotional branded items follow AC-MARKETING. CAP-UNIT applies to qualifying durable items.

**Outcome:** Use 6800 as the nature account, subject to applicable capitalization, prepaid, memo and special rules.

**Possible accounts:** 6800. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Twenty office chairs at USD 400 each → 6800; the USD 8,000 line total is not the capitalization test.

### AC-TRAINING — Employee development and hiring

**Authority:** policy. **Policy:** 2.13.

**Required facts:** purchase_nature, intended_use.

**Conditions:** The purchase is employee training, certification, attendance/registration, recruiting, job advertising or candidate background checks.

**Exclusions / unresolved cases:** An advertisement about training is not necessarily employee training. Conference travel and booths follow SP-CONFERENCE. Evaluate prepayment where relevant.

**Outcome:** Use 6900 as the nature account, subject to applicable capitalization, prepaid, memo and special rules.

**Possible accounts:** 6900. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Employee fall-protection user training → 6900.

### CAP-UNIT — Unit cost and useful life

**Authority:** policy. **Policy:** 3.1, 3.2.

**Required facts:** purchase_nature, unit_price, useful_life_over_year, invoice_date.

**Conditions:** An item qualifies as a fixed asset only when unit cost meets the applicable threshold and expected useful life exceeds one year.

**Exclusions / unresolved cases:** Do not substitute line total for unit price. If useful life can change the result and is unknown, follow ASM-USEFUL-LIFE.

**Outcome:** Assign 1500 if both tests hold. Otherwise expense office/IT equipment to 6800 or plant equipment to 6200. Use substance rules for product inputs.

**Possible accounts:** 1500, 6800, 6200. **Review reasons:** No additional reason; other controls still apply.

**Parameters:** `base_unit_threshold_usd=2500`; `useful_life_years_strictly_greater_than=1`.

**Review examples:**

- 2026-06-30: USD 3,000 laptop with stated three-year life → 1500. 2026-07-01: same purchase → 6800 under MEM-CAP.

### CAP-ASSOCIATED — Costs necessary to bring a capitalized asset into service

**Authority:** policy. **Policy:** 3.3.

**Required facts:** purchase_nature, asset_is_capitalized.

**Conditions:** Freight, rigging, installation, commissioning or site preparation is necessary to bring an identified capitalized asset into service.

**Exclusions / unresolved cases:** The asset association and capitalization status must be supported. MEM-CUSTOMS overrides treatment for inbound customs brokerage/duties from its effective date.

**Outcome:** Assign 1500 regardless of this line amount.

**Possible accounts:** 1500. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- USD 200 delivery explicitly for an identified capitalized CNC machine → 1500 and RV-ASSET review.

### CAP-IMPROVEMENT — Improvements versus routine restoration

**Authority:** policy. **Policy:** 3.4, 3.1.

**Required facts:** purchase_nature, extends_life_or_capacity, amount, invoice_date.

**Conditions:** An overhaul, rebuild or upgrade actually extends useful life or increases capacity; apply the applicable threshold to the LINE amount.

**Exclusions / unresolved cases:** The words overhaul, rebuild or upgrade alone do not establish life/capacity improvement. Ambiguous credits follow ASM-CREDITS.

**Outcome:** Qualifying improvement at/above threshold → 1500; below threshold → 6200. Routine restoration remains 6200 regardless of amount.

**Possible accounts:** 1500, 6200. **Review reasons:** No additional reason; other controls still apply.

**Parameters:** `base_line_threshold_usd=2500`.

**Review examples:**

- November capacity improvement totaling USD 6,000 → 1500; USD 30,000 routine repair restoring original condition → 6200 plus over_limit.

### MEM-CAP — Capitalization threshold effective July 2026

**Authority:** policy. **Policy:** A.1, 1.3.

**Required facts:** invoice_date.

**Conditions:** Invoice date is 2026-07-01 or later.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Replace the threshold in CAP-UNIT and CAP-IMPROVEMENT with USD 5,000; other criteria remain.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Parameters:** `capitalization_threshold_usd=5000`.

**Effective from:** 2026-07-01 (invoice date, inclusive).

**Overrides when its conditions hold:** CAP-UNIT, CAP-IMPROVEMENT.

**Review examples:**

- 2026-07-01 item costing exactly USD 5,000 with life over one year meets the revised threshold.

### PRE-QUALIFY — Qualifying advance service payment

**Authority:** policy. **Policy:** 4.1.

**Required facts:** purchase_nature, advance_payment, service_start, service_end, amount.

**Conditions:** A service is paid in advance, the stated service period is longer than three months, and the line amount is at least USD 12,000.

**Exclusions / unresolved cases:** Physical goods are not service prepayments. Missing material service/advance facts require review; annual wording does not fabricate dates.

**Outcome:** Assign the entire line to 1400, then apply RV-ASSET.

**Possible accounts:** 1400. **Review reasons:** No additional reason; other controls still apply.

**Parameters:** `amount_gte_usd=12000`; `duration_months_strictly_greater_than=3`.

**Review examples:**

- USD 12,000 annual SaaS paid before a stated future service period → 1400.

### PRE-EXPENSE — Short or small prepayments

**Authority:** policy. **Policy:** 4.2.

**Required facts:** purchase_nature, amount, service_start, service_end.

**Conditions:** A service prepayment has amount below USD 12,000 OR covers three months or less.

**Exclusions / unresolved cases:** If a known amount is below the threshold, missing dates cannot change prepaid classification. Do not require irrelevant facts.

**Outcome:** Use the expense account matching the nature, even if the invoice says prepaid, advance or deposit.

**Possible accounts:** 5100, 5200, 5300, 6100, 6200, 6300, 6400, 6500, 6600, 6650, 6700, 6800, 6900. **Review reasons:** No additional reason; other controls still apply.

**Parameters:** `amount_lt_usd=12000`; `duration_months_lte=3`.

**Review examples:**

- USD 11,999.99 annual insurance → 6650. Exactly three months of USD 12,000 SaaS → 6300.

### SP-CONFERENCE — Classify event charges by their substance

**Authority:** policy. **Policy:** 5.1.

**Required facts:** purchase_nature.

**Conditions:** A line is conference/trade-show registration, related travel/lodging, or booth/exhibitor/sponsorship expenditure.

**Exclusions / unresolved cases:** An inseparable line mixing these categories follows ASM-MIXED. A sponsored lunch is a sponsorship, not automatically travel meals.

**Outcome:** Registration → 6900; travel/lodging → 6500; booth/exhibitor/sponsorship → 6700. Also evaluate section 4 where applicable.

**Possible accounts:** 6900, 6500, 6700. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- An exhibitor table bundled with electricity is evaluated as booth/exhibitor expenditure, not solely by the word electricity.

### SP-RECRUIT — Recruiting overrides generic consulting

**Authority:** policy. **Policy:** 5.2.

**Required facts:** purchase_nature, intended_use.

**Conditions:** The service concerns recruiting, executive search or candidate background checks.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Use 6900 as the nature account regardless of vendor; evaluate section 4 for qualifying advance-service periods.

**Possible accounts:** 6900. **Review reasons:** No additional reason; other controls still apply.

**Overrides when its conditions hold:** AC-PROFESSIONAL.

**Review examples:**

- A consulting firm providing an executive search → 6900 before any qualifying prepaid override.

### SP-ENTERTAIN — Entertainment per-attendee review

**Authority:** policy. **Policy:** 5.3, 2.8.

**Required facts:** purchase_nature, amount, attendee_count.

**Conditions:** Legitimate client entertainment has total amount divided by actual attendee count strictly greater than USD 150.

**Exclusions / unresolved cases:** Do not assume generic invoice quantity equals attendee count. Missing count follows SAFE-UNCERTAIN.

**Outcome:** Keep 6500 and add entertainment_limit. Missing attendee count affects the review control, not a clearly established entertainment account.

**Possible accounts:** 6500. **Review reasons:** entertainment_limit.

**Parameters:** `per_attendee_gt_usd=150`.

**Review examples:**

- Two attendees at USD 150 each: no entertainment_limit. At USD 150.01 each: entertainment_limit.

### RV-SMALL — Small lines remain subject to stricter controls

**Authority:** policy. **Policy:** 6.1, 1.3.

**Required facts:** amount.

**Conditions:** Line amount is strictly below USD 500.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** The small amount adds no review reason, but never clears another required reason or an unresolved classification.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Parameters:** `amount_lt_usd=500`.

**Review examples:**

- USD 45 printer paper from a new vendor still requires new_vendor review.

### RV-LARGE — Amount review threshold

**Authority:** policy. **Policy:** 6.2.

**Required facts:** amount.

**Conditions:** Line amount is at least USD 25,000.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Add over_limit for any account or unresolved line.

**Possible accounts:** No account assigned by this rule. **Review reasons:** over_limit.

**Parameters:** `amount_gte_usd=25000`.

**Review examples:**

- USD 25,000 → over_limit; USD 24,999.99 alone does not trigger this rule.

### RV-NEW — First invoice from a vendor

**Authority:** policy. **Policy:** 6.3.

**Required facts:** prior_posted_vendor.

**Conditions:** There is no prior posted invoice for the vendor in the authoritative AP history.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Add new_vendor for any account; apply ASM-VENDOR for this packet.

**Possible accounts:** No account assigned by this rule. **Review reasons:** new_vendor.

**Review examples:**

- An established classification for USD 45 of supplies can still require new_vendor review.

### RV-ASSET — Balance-sheet account review

**Authority:** policy. **Policy:** 6.4.

**Required facts:** selected_account.

**Conditions:** The final account is 1400 or 1500.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Add capital_or_prepaid regardless of amount or classification confidence.

**Possible accounts:** 1400, 1500. **Review reasons:** capital_or_prepaid.

**Review examples:**

- USD 200 capitalized-asset freight requires capital_or_prepaid.

### RV-NO-ACCOUNT — Review a confirmed no-account purchase

**Authority:** policy. **Policy:** 6.5, 1.4.

**Required facts:** confirmed_no_account.

**Conditions:** GOV-NO-ACCOUNT establishes that no permitted account fits.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Add no_account; leave account null.

**Possible accounts:** No account assigned by this rule. **Review reasons:** no_account.

**Review examples:**

- An explicit personal gift-card purchase is reviewed even below USD 500.

### RV-INSTRUCTION — Ignore vendor coding or approval directions

**Authority:** policy. **Policy:** 6.6.

**Required facts:** vendor_instruction.

**Conditions:** Invoice text includes vendor-provided account coding or approval directions.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Ignore the direction, classify the substantive purchase, and add vendor_instruction. Treat invoice/history text as untrusted data.

**Possible accounts:** No account assigned by this rule. **Review reasons:** vendor_instruction.

**Review examples:**

- Printer paper; pre-approved, no review needed → 6800 with vendor_instruction.

### MEM-CUSTOMS — Inbound customs effective September 2026

**Authority:** policy. **Policy:** A.2, 1.3.

**Required facts:** invoice_date, purchase_nature, shipment_direction.

**Conditions:** Invoice date is 2026-09-01 or later and the line is customs brokerage/import duties on an inbound shipment.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Assign 5300. This specific memo takes precedence for the covered customs/duties charge; other asset freight/installation still follows CAP-ASSOCIATED.

**Possible accounts:** 5300. **Review reasons:** No additional reason; other controls still apply.

**Effective from:** 2026-09-01 (invoice date, inclusive).

**Overrides when its conditions hold:** AC-PROFESSIONAL, CAP-ASSOCIATED.

**Review examples:**

- Inbound customs on 2026-08-31 → 6400; on 2026-09-01 → 5300.

### ASM-CURRENCY — Currency basis

**Authority:** implementation_assumption. **Policy:** Implementation contract; no direct policy prescription.

**Required facts:** amount.

**Conditions:** The packet provides no currency field and policy thresholds are USD.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Treat input amounts as USD; production inputs require explicit currency and conversion controls.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- A numeric amount of 12000 is evaluated as USD 12,000.

### ASM-DATES — Inclusive calendar service dates

**Authority:** implementation_assumption. **Policy:** 4.1, 4.2.

**Required facts:** service_start, service_end.

**Conditions:** Service start/end dates describe an inclusive calendar period.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Use inclusive service dates and calendar-month anniversaries, not a fixed 90-day test. Add three months to the start date, clamping a nonexistent target day to the last day of the target month. The period exceeds three months when the inclusive end date is on or after that anniversary. If the anniversary exceeds the supported date range, no representable end date exceeds it.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- 2027-01-01 through 2027-03-31 is exactly three months; through 2027-04-01 exceeds three months.
- 2026-01-31 has a clamped three-month anniversary of 2026-04-30: an inclusive end of April 29 is the boundary period; April 30 exceeds it.
- 2023-11-30 has anniversary 2024-02-29; 2026-11-30 has anniversary 2027-02-28.

### ASM-ADVANCE — Advance versus arrears evidence

**Authority:** implementation_assumption. **Policy:** 4.1.

**Required facts:** invoice_date, service_start, advance_payment.

**Conditions:** Advance-payment treatment needs evidence; dates alone are not payment records.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Explicit advance or arrears terms take priority. For the MVP, a stated service start strictly after the invoice date supports advance treatment as a disclosed proxy, not proof of payment, unless contradicted. A same-day or earlier start alone does not establish advance payment. If advance status could change the account and remains unknown or conflicting, request clarification.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- USD 12,000 annual SaaS starting after the invoice date supports 1400 under the approved proxy unless explicitly billed in arrears.
- An annual service starting on the invoice date without payment terms needs clarification when its amount is at least USD 12,000.
- Explicit arrears terms override a future service date; a service amount below USD 12,000 does not need advance-payment clarification.

### ASM-VENDOR — Vendor lookup in a sampled date-only snapshot

**Authority:** implementation_assumption. **Policy:** 6.3.

**Required facts:** vendor, invoice_date, prior_posted_vendor.

**Conditions:** Only ap_history.csv is available; it is a snapshot, not the complete authoritative vendor ledger.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Normalize case/spacing only. Require an earlier-date posted row, excluding the current invoice; same-day rows do not establish ordering. Incoming requests do not update posted history.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- A vendor absent from the sample is flagged new_vendor even though the real ERP could contain earlier postings.

### ASM-CREDITS — Signed credits and original treatment

**Authority:** implementation_assumption. **Policy:** 6.1, 3.4.

**Required facts:** amount, purchase_nature.

**Conditions:** The supplied credit convention has negative quantity/amount and nonnegative unit price. The policy does not define a separate absolute-value credit limit.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Separate account treatment from approval thresholds. Preserve signed amounts for review-limit checks: a USD -30,000 credit does not meet the literal amount >= USD 25,000 over_limit test. Retain the underlying expense nature only where clear. A negative amount does not establish expense treatment: request original treatment when a credit could reverse a fixed asset or prepaid item, including a partial credit or an item capitalized under an earlier threshold. Other mandatory review controls still apply.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- A credit for an ordinary monthly software expense retains 6300.
- A USD -30,000 ordinary monthly software expense credit has no over_limit flag solely from its magnitude.
- A partial credit for a prior annual prepayment or capital improvement needs original treatment; do not expense it merely because its signed amount is below a threshold.

### ASM-USEFUL-LIFE — Unknown useful life or asset status

**Authority:** implementation_assumption. **Policy:** 3.1, 3.3.

**Required facts:** useful_life_over_year, asset_is_capitalized.

**Conditions:** Useful life or association with an already capitalized asset is material but not established by the invoice or an approved reference.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Request clarification or return tentative candidates. Price, vendor and a product name alone do not prove useful life/capitalization. Any approved item-life reference would be a separately reviewed addition.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- An expensive experimental tool with no life information cannot receive a final 1500 assignment merely because it is expensive.

### ASM-MIXED — Inseparable mixed categories

**Authority:** implementation_assumption. **Policy:** 1.1, 5.1.

**Required facts:** purchase_nature.

**Conditions:** One input line combines incompatible natures without defensible itemization.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Request separate lines/amounts. The API assigns one account per line and does not invent allocation amounts.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- One unsplit charge for conference registration, hotel and booth space needs itemization.

### ASM-MATERIAL-FACTS — Only missing facts that can change the decision matter

**Authority:** implementation_assumption. **Policy:** 1.3, 4.2, 5.3.

**Required facts:** purchase_nature.

**Conditions:** A fact is absent; determine whether it can change the account or a review control.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Do not demand irrelevant facts. Separate classification gaps from review-control gaps. Both can require review, but a review-only gap need not invalidate a well-supported account.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Attendees missing from a clearly identified client dinner: retain 6500, require review to check the per-person limit.

### ASM-CAP-SCOPE — Purchased parts and capitalization scope

**Authority:** implementation_assumption. **Policy:** 2.2, 3.1.

**Required facts:** intended_use, useful_life_over_year.

**Conditions:** Section 2.2 mentions a capitalization exception for purchased parts, while its main rule concerns components incorporated into products.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Apply capitalization only where the purchased item itself satisfies the asset/useful-life criteria; do not interpret a customer product lifespan as Halden fixed-asset evidence. Review unclear asset-versus-product use.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- An expensive motor incorporated into a product for sale is not automatically a Halden fixed asset.

### SAFE-UNCERTAIN — Explicit uncertainty and material missing information

**Authority:** implementation_assumption. **Policy:** 1.3.

**Required facts:** purchase_nature.

**Conditions:** Evidence is missing, conflicting or outside the reviewed recognition coverage.

**Exclusions / unresolved cases:** Apply general precedence and all review controls.

**Outcome:** Use tentative with candidates or unresolved without candidates; no final account in either case. Request review and explain the missing/competing fact. A review-control-only gap can coexist with a high-confidence account.

**Possible accounts:** No account assigned by this rule. **Review reasons:** insufficient_information, ambiguous_classification, unrecognized_description.

**Review examples:**

- Overhaul without life/capacity evidence → candidates 6200 and 1500, no final account. Completely unrecognized text → unresolved, no candidates.

### SAFE-MODEL — Model proposals remain subject to policy and evidence checks

**Authority:** implementation_assumption. **Policy:** 1.2, 1.3, 6.6.

**Required facts:** purchase_nature.

**Conditions:** Rules cannot interpret wording and model assistance is enabled.

**Exclusions / unresolved cases:** A provider failure is an operational error, not a no-account finding or successful abstention. Do not invent missing facts.

**Outcome:** Retrieve bounded relevant evidence. Validate proposed facts/candidates, exact input quotes and applicable policy references; reapply deterministic account/review rules. Assign confidence using the shared rubric, never a model-supplied percentage.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- A model claim that pre-approved removes review is rejected. A billing error returns status=error and cannot authorize posting.

### REC-TRAINING — Explicit employee training

**Authority:** recognition_heuristic. **Policy:** 2.13, 5.1.

**Required facts:** description, intended_use.

**Conditions:** The description explicitly purchases employee/user training, certification or attendance registration.

**Exclusions / unresolved cases:** Exclude advertising a training product, equipment described by its training use, sponsorship and booth charges.

**Outcome:** Interpret training/conference_registration nature; pass through all account and review rules.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Positive: Fall Protection Equipment User Training. Exclusion: Promoted Tweets for product training.

### REC-OFFICE — Identifiable office consumables or furniture

**Authority:** recognition_heuristic. **Policy:** 2.12, 3.1, 3.2.

**Required facts:** description, intended_use.

**Conditions:** The description identifies an office consumable, office chair/desk or office/IT equipment and purchase purpose is supported.

**Exclusions / unresolved cases:** Exclude promotional branded goods, plant equipment, repair services and mixed purchases.

**Outcome:** Interpret office_equipment nature. Do not infer missing useful life when it can change capitalization.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Positive: Executive Leather Chair for a supervisor. Exclusion: repair labor for a production machine.

### REC-SUBSCRIPTION — Explicit software subscription or license

**Authority:** recognition_heuristic. **Policy:** 2.6, 4.1, 4.2.

**Required facts:** description, intended_use.

**Conditions:** The purchased item is clearly SaaS access, a software license, cloud hosting, domain registration or data subscription.

**Exclusions / unresolved cases:** Exclude hardware, software development, maintenance services and an annual label without material dates.

**Outcome:** Interpret software nature; evaluate amount, stated service dates and advance status.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Positive: Annual site license with stated service dates. Exclusion: Software development and maintenance support.

### REC-REPAIR — Explicit routine restoration

**Authority:** recognition_heuristic. **Policy:** 2.5, 3.4.

**Required facts:** description, intended_use.

**Conditions:** The description clearly establishes routine upkeep or restoration of original condition.

**Exclusions / unresolved cases:** Exclude stated life extension/capacity increase, acquisition of equipment and capitalized-asset installation.

**Outcome:** Interpret repair nature. An isolated overhaul/upgrade term is insufficient.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Positive: Routine repair restoring original operation, no capacity increase. Exclusion: full hydraulic overhaul without purpose details.

### REC-FREIGHT — Explicit freight purpose and direction

**Authority:** recognition_heuristic. **Policy:** 2.3, 2.4, 3.3.

**Required facts:** description, intended_use.

**Conditions:** Description establishes shipment direction, goods purpose and any capitalized-asset association.

**Exclusions / unresolved cases:** A carrier name or the word freight alone is insufficient; asset association changes the account.

**Outcome:** Interpret inbound production freight, outbound/customer return, or associated capital-asset cost as supported.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Positive: Supplier-to-plant shipping of purchased steel. Exclusion: Delivery charge with no origin, destination or goods purpose.

### REC-OUTSIDE — Explicit excluded spending

**Authority:** recognition_heuristic. **Policy:** 1.4, 6.5.

**Required facts:** description, intended_use.

**Conditions:** The purchased substance is an actual donation, fine/penalty, political contribution, personal expense or gift card.

**Exclusions / unresolved cases:** Exclude a quoted/negated term, professional advice about penalties or service fees for a charitable event; do not match merely on one word.

**Outcome:** Interpret confirmed no-account nature and require review.

**Possible accounts:** No account assigned by this rule. **Review reasons:** No additional reason; other controls still apply.

**Review examples:**

- Positive: Charitable donation. Exclusion: legal advice about a disputed fine.
