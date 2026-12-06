# Demo dataset

Demo mode needs no credentials. It serves one synthetic GAM network and one synthetic SpringServe account, generated deterministically for the 90 days ending **yesterday** (America/New_York). Set `OPENADS_DEMO_END_DATE=YYYY-MM-DD` to pin the last day, so answers are reproducible.

Every name is fictional. Domains use the reserved `.example` TLD.

## Inventory

| Platform | Site | Units | Format |
| --- | --- | --- | --- |
| GAM | Acme Media (`acme-news`) | 2 desktop, 2 mobile ad units | display |
| GAM | Fabrikam Living (`fabrikam-living`) | 1 desktop, 1 mobile | display |
| GAM | Northwind Video (`northwind-video`) | preroll, midroll | web video |
| SpringServe | Northwind Video | Web Preroll supply tag | web video |
| SpringServe | Contoso Streaming (`contoso-tv`) | CTV Preroll (2×15 s pod), CTV Midroll (4×30 s pod), one supply router | CTV |
| SpringServe | Litware FAST Channels (`litware-fast`) | FAST Midroll | CTV |

GAM demand covers every demand channel GAM reports:

| Demand channel | Demand |
| --- | --- |
| Ad server | 8 direct line items (standard and sponsorship) across 7 advertisers |
| Ad Exchange | AdX backfill for display and video |
| Preferred Deals | `li-9301` Margie's Travel deal (US desktop) |
| Header bidding | Prebid line items for Bluefin Exchange, Coho SSP and Lamna Bidder |
| Open Bidding | yield groups `yg-9201` Kestrel Exchange and `yg-9202` Osprey Ads |
| AdSense | AdSense backfill |
| House | Acme Subscriptions house promo |

GAM also has 4 Unified Pricing Rules (`pr-401`–`pr-404`) and 15 creatives with approval statuses (approved, disapproved, pending review). SpringServe has six demand tags across tiers 1–4; its demand channels are Programmatic, Direct and House.

## Grain and conventions

- Daily rows by ad unit / supply tag × demand × country (US, GB, CA, IN) × device; hourly drill-down for up to 7 days.
- At demand level, `requests` are demand requests (calls that reached that demand). At supply level they are ad requests; for CTV pods they are **slot** requests, so fill = slot fill.
- **Demand channel** (`demand_channel`) is a demand-level dimension. **Ad size** (`ad_size`) works at any level: requests split evenly over a unit's sizes, impressions by size fill weight (320×50 fills about half as well as 300×250). Totals are conserved.
- **Viewability**: `measurable_impressions` and `viewable_impressions` (Active View). Display is about 93 % measurable and 66 % viewable, web video 88 % / 74 %, CTV is not measured. Derived: `viewability_rate`, `measurability_rate`, `unfilled_impressions`.
- Weekends: display and web video traffic −16 %, CTV +18 %. A gentle upward trend in traffic and eCPM over the 90 days.

## Planted scenarios

Offsets are days relative to the last day (0 = yesterday). Tests assert each one.

| Key | What happens | Where | Cause in change history | Tool that should find it |
| --- | --- | --- | --- | --- |
| `adx_mobile_fill_drop` | Day 0 from 11:00: AdX impressions −88 % → network revenue down ~7–10 % | GAM · Acme Media · mobile · Google Ad Exchange | 10:40 `li-9001` targeting excluded AMP pages | Revenue Drop Detective (P0.1) |
| `video_floor_raise` | From day −10: eCPM +25 %, fill −40 %, revenue −25 % | GAM · Northwind Video · video | `pr-401` floor 6.00 → 9.00 USD | Floor Lab (P0.6), Revenue Drop Detective |
| `fabrikam_vast_errors` | From day −3 18:00: error rate 3 % → 38 % (codes 402, 303), impressions −40 % | SpringServe · `dt-8001` Fabrikam CTV – PMP | `vast_endpoint_url` changed | SpringServe Copilot (P0.5), Delivery Doctor, VAST Inspector |
| `underdelivery_gam` | Delivering ~55 % of pace | `li-5001` Tailspin Toys – Q4 Holiday – Video | narrow key-value (`genre=kids`), 1/day frequency cap | Delivery Doctor (P0.4) |
| `creative_size_mismatch` | Zero delivery since launch | `li-5101` Woodgrove Bank – Always On | only creative is 970×250; line wants 300×250, 728×90 | Campaign QA (P0.3), Delivery Doctor |
| `underdelivery_springserve` | ~60 % of pace | `dt-8004` Adatum Video – Direct (tier 3) | sits behind tiers 1–2 | Delivery Doctor (SpringServe) |
| `high_timeouts` | Timeout rate ~12 % | `dt-8005` Fourth Coffee DSP – Open | `timeout_ms` raised 2000 → 2500 on day −2 | SpringServe Copilot scorecard |
| `low_midroll_pod_fill` | Slot fill ~0.51 vs preroll ~0.80 | `st-602` Contoso – CTV Midroll | pod grew 3 → 4 slots on day −14 | SpringServe Copilot pod health |
| `overpacing_gam` | ~260 % of even pace; 77 % of goal delivered with 30 % of the flight gone | `li-5401` Margie's Travel – Winter Sale | created day −8 with `delivery_rate_type` AS_FAST_AS_POSSIBLE | Pacing / Delivery Doctor (GAM G3) |
| `underpacing_competition` | ~41 % of pace, flight ends in 2 days | `li-5501` Alpine Ski House – Weekend Push | shares `au-1001` with the priority-4 Proseware sponsorship | Pacing / Delivery Doctor (GAM G3) |
| `creative_not_approved` | Zero delivery since launch (day −2) | `li-5601` Trey Research | `cr-7601` disapproved (day −2 13:10), `cr-7602` pending review | Delivery Doctor, Trafficking QA (GAM G3, G5) |
| `low_viewability_unit` | 38 % viewable vs 58–74 % elsewhere | `au-1004` acme-news/mobile/article_mid | below-the-fold slot | Yield analysis (GAM G4) |
| `weak_size_fill` | 320×50 fills ~47 % vs ~80 % for 300×250 | mobile banner units | thin demand for the size | Unfilled analysis (GAM G4) |
| `upr_floor_above_clearing` | Fabrikam display fill ~25 pts below Acme; AdX eCPM below the floor | `pr-404` Fabrikam Living – Display (3.50 USD) | rule predates the window | Pricing-rule review (GAM G4), Floor Lab |
| `upr_overlap` | Two rules target the same unit | `au-2002` in `pr-403` and `pr-404` | — | Pricing-rule review (GAM G4) |
| `weak_open_bidding_partner` | 9 % timeouts, lowest win rate | `yg-9202` Osprey Ads | — | Partner leaderboard (GAM G4) |
| `creative_qa` | Trafficking mistakes on creatives | `cr-7301` click URL is `http://`; `cr-7502` impression tracker has a fixed cache-buster | — | Trafficking QA (GAM G5) |

Noise: a few unrelated changes sit close to the planted ones (a Proseware creative edit on day 0, a Tailspin frequency-cap edit on day −1) so tools must pick the change that matches the affected dimension and time.

## Sample files

`openads-gam demo export DIR` writes:

- `sample_io.csv` — the Tailspin Toys IO. Planted mismatches vs trafficking: Video line end date (+5 days), CPM (18 vs 16 USD), frequency cap (3 vs 1/day); Display line geo (adds GB) and sizes (adds 300×600).
- `dsp_report.csv` — buyer-side daily delivery for the direct line items, last 30 days. Planted: Wide World Importers mobile counted 22 % lower (rendered vs served); Tailspin Display shifted by the UTC / New York time-zone offset (daily gaps that cancel over the month). Everything else is within ±2.5 %.

The Discrepancy Reconciler also reads these from `openads_core.connectors.demo.samples` (pass `demo:<name>` as the report):

- `ssp_partner_report.csv` (SpringServe) — an SSP-style export with a preamble, US dates, `$` and thousands separators and Gross / IVT / Net columns. Planted: Bluefin Exchange removes ~12 % SIVT on dt-8002; one row (`BF-PMP-77`) is a deal that does not exist on the ad server.
- `verification_report.csv` (SpringServe) — a verification-vendor export with names only (upper case, different punctuation), device names and GIVT / SIVT columns. Planted: Adatum Video Direct CTV (dt-8004) drops to ~55 % of the ad server six days before the end.

The refresh / lazy-load view (`refresh_impact`) reads two more synthetic samples (pass `demo:<name>`):

- `refresh_test.csv` — a 14-day A/B test on article pages: control vs a 30-second in-view refresh, with page views, ad requests, impressions, revenue, measurable / viewable impressions and clicks per refresh count. Planted: page RPM up ~12 %, viewability down ~13 pts (a **mixed** result); refreshes 2 and 3+ are ~18 % of impressions but ~6 % of revenue, mostly not viewable, so the suggested cap is 1.
- `lazy_load_test.csv` — 14 days before and after lazy-load on the mobile article units. Planted: ad requests per page view −21 %, viewability +18 pts, eCPM +25 %, page RPM +2.5 % (**helps**).

The morning summary and the default alert rules find, on the last day: the AdX mobile fill drop (GAM), Fabrikam CTV's revenue drop and VAST error rate (SpringServe), and Fourth Coffee DSP's timeouts. The weekly partner review also flags Osprey Ads' timeouts.
