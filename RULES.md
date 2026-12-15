# AP coding rules

Policy v7 and ruleset 0.2.0. Regenerate this index with `python run.py spec --write`.

The [policy](policy.md) governs coding. The [catalog](specs/rule_catalog.json) records parameters, assumptions, examples and precedence. Its [sign-off](specs/phase1-signoff.json) covers the original specification. Archived recognition heuristics remain in that signed file only.

[Materiality](ap_coder/materiality.py) checks which gaps matter. [Accounting rules](ap_coder/rules.py) apply the treatments and controls. [Confidence](ap_coder/confidence.py) assigns a level and any conditional candidates. Mandatory review applies at every confidence level.

| Rule ID | Treatment or control | Policy sections | Parameters or effective date |
| --- | --- | --- | --- |
| GOV-ACCOUNTS | One permitted account per line | 1.1 |  |
| GOV-SUBSTANCE | Substance takes precedence over vendor and history | 1.2 |  |
| GOV-PRECEDENCE | Dated memos and stricter review controls | 1.3 |  |
| GOV-NO-ACCOUNT | Confirmed spending outside the permitted chart | 1.4, 6.5 |  |
| AC-RAW | Production raw materials | 2.1 |  |
| AC-COMPONENT | Components incorporated into finished products | 2.2 |  |
| AC-INBOUND | Inbound production freight | 2.3 |  |
| AC-OUTBOUND | Outbound freight and Halden-paid customer returns | 2.4 |  |
| AC-REPAIR | Routine repair and small plant items | 2.5 |  |
| AC-SOFTWARE | Software licenses, subscriptions and hosting | 2.6 |  |
| AC-PROFESSIONAL | External professional services and pre-memo customs | 2.7 |  |
| AC-TRAVEL | Business travel and client entertainment | 2.8 |  |
| AC-UTILITIES | Routine utility consumption | 2.9 |  |
| AC-INSURANCE | Insurance premiums | 2.10 |  |
| AC-MARKETING | Promotion, advertising, booths and sponsorships | 2.11 |  |
| AC-OFFICE | Office consumables and small office equipment | 2.12 |  |
| AC-TRAINING | Employee development and hiring | 2.13 |  |
| CAP-UNIT | Unit cost and useful life | 3.1, 3.2 | `base_unit_threshold_usd=2500`, `useful_life_years_strictly_greater_than=1` |
| CAP-ASSOCIATED | Costs necessary to bring a capitalized asset into service | 3.3 |  |
| CAP-IMPROVEMENT | Improvements versus routine restoration | 3.4, 3.1 | `base_line_threshold_usd=2500` |
| MEM-CAP | Capitalization threshold effective July 2026 | A.1, 1.3 | `capitalization_threshold_usd=5000`, From 2026-07-01 |
| PRE-QUALIFY | Qualifying advance service payment | 4.1 | `amount_gte_usd=12000`, `duration_months_strictly_greater_than=3` |
| PRE-EXPENSE | Short or small prepayments | 4.2 | `amount_lt_usd=12000`, `duration_months_lte=3` |
| SP-CONFERENCE | Classify event charges by their substance | 5.1 |  |
| SP-RECRUIT | Recruiting overrides generic consulting | 5.2 |  |
| SP-ENTERTAIN | Entertainment per-attendee review | 5.3, 2.8 | `per_attendee_gt_usd=150` |
| RV-SMALL | Small lines remain subject to stricter controls | 6.1, 1.3 | `amount_lt_usd=500` |
| RV-LARGE | Amount review threshold | 6.2 | `amount_gte_usd=25000` |
| RV-NEW | First invoice from a vendor | 6.3 |  |
| RV-ASSET | Balance-sheet account review | 6.4 |  |
| RV-NO-ACCOUNT | Review a confirmed no-account purchase | 6.5, 1.4 |  |
| RV-INSTRUCTION | Ignore vendor coding or approval directions | 6.6 |  |
| MEM-CUSTOMS | Inbound customs effective September 2026 | A.2, 1.3 | From 2026-09-01 |
| ASM-CURRENCY | Currency basis | Implementation |  |
| ASM-DATES | Inclusive calendar service dates | 4.1, 4.2 |  |
| ASM-ADVANCE | Advance versus arrears evidence | 4.1 |  |
| ASM-VENDOR | Vendor lookup in a sampled date-only snapshot | 6.3 |  |
| ASM-CREDITS | Signed credits and original treatment | 6.1, 3.4 |  |
| ASM-USEFUL-LIFE | Unknown useful life or asset status | 3.1, 3.3 |  |
| ASM-MIXED | Inseparable mixed categories | 1.1, 5.1 |  |
| ASM-MATERIAL-FACTS | Only missing facts that can change the decision matter | 1.3, 4.2, 5.3 |  |
| ASM-CAP-SCOPE | Purchased parts and capitalization scope | 2.2, 3.1 |  |
| SAFE-UNCERTAIN | Explicit uncertainty and material missing information | 1.3 |  |
| SAFE-MODEL | Model proposals remain subject to policy and evidence checks | 1.2, 1.3, 6.6 |  |
