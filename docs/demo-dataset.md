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

Demand: AdX backfill, three Prebid bidders (Bluefin Exchange, Coho SSP, Lamna Bidder), five direct GAM line items, and six SpringServe demand tags across tiers 1–4.

## Grain and conventions

- Daily rows by ad unit / supply tag × demand × country (US, GB, CA, IN) × device; hourly drill-down for up to 7 days.
- At demand level, `requests` are demand requests (calls that reached that demand). At supply level they are ad requests; for CTV pods they are **slot** requests, so fill = slot fill.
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

Noise: a few unrelated changes sit close to the planted ones (a Proseware creative edit on day 0, a Tailspin frequency-cap edit on day −1) so tools must pick the change that matches the affected dimension and time.

## Sample files

`openads-gam demo export DIR` writes:

- `sample_io.csv` — the Tailspin Toys IO. Planted mismatches vs trafficking: Video line end date (+5 days), CPM (18 vs 16 USD), frequency cap (3 vs 1/day); Display line geo (adds GB) and sizes (adds 300×600).
- `dsp_report.csv` — buyer-side daily delivery for the direct line items, last 30 days. Planted: Wide World Importers mobile counted 22 % lower (rendered vs served); Tailspin Display shifted by the UTC / New York time-zone offset (daily gaps that cancel over the month). Everything else is within ±2.5 %.
