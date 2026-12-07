# Adding a series to the China fuels report

This report **only reads** landing tables. Scrapes and Bloomberg pulls live in
sibling repo `oil_data_ingest`. Add data there first, then wire the chart/scorecard here.

```
oil_data_ingest (fetch → parquet)  →  desk_reports/china_fuels (HTML email)
```

Scheduled send: `run_daily.bat` (refresh ingest, then `report.py`).

---

## Which path?

| Kind of series | Ingest config | Landing file | Report `group` / section |
|----------------|---------------|--------------|---------------------------|
| SunSirs China spot (HTML) | `oil_data_ingest/config/sunsirs.yaml` | `…/sunsirs/prices.parquet` (+ optional `benchmark_history.parquet`) | SunSirs scorecard / levels / spreads / incentives (unified; charts default 2y) |
| JLC / BBG index (Bloomberg) | `oil_data_ingest/config/jlc_cracks.yaml` | `…/jlc/cracks.parquet` | Filter on `group`: `cracks`, `export_arb`, or `guided` |

---

## A. Add a SunSirs spot product

1. **Ingest** — edit `oil_data_ingest/config/sunsirs.yaml`:
   - Pick a stable key (`product` column), e.g. `naphtha`.
   - Set `id` / `url` from the SunSirs UK product page.
   - `enabled: true`.
2. **Pull** (from `oil_data_ingest`, using `Coding\.venv`):

   ```powershell
   python scripts/fetch_sunsirs.py --product naphtha
   ```

3. **Report** — edit `china_fuels/report.py` (and `incentives.py` if needed):
   - Add the key to `PRODUCT_ORDER` (scorecard + levels chart order) for fuels.
   - Optionally add a short name in `PRODUCT_DISPLAY`.
   - If you want a new **slate spread**, extend `slate_spreads` / `spreads_figure`.
   - For **gasoline vs petchem incentives**, add a row to `SPREAD_SPECS` in
     `china_fuels/incentives.py` (signed so **+ = petchem favoured**; set
     `tax_basis` / CT in ingest config). Also add the label to the right
     `CHART_GROUPS` swing-point bucket (reformer / FCC / C4 / cracker / downstream).
4. **Check**:

   ```powershell
   python report.py --save-only
   ```

   Open the HTML under `scratch/`.

---

## B. Add a Bloomberg / JLC series

1. **Ingest** — edit `oil_data_ingest/config/jlc_cracks.yaml` under `tickers:`:

   ```yaml
   my_series_key:
     bloomberg: "TICKER Index"   # exact BBG yellow-key string
     label: "Human-readable DES / desk name"
     group: export_arb           # cracks | export_arb | guided (or a new group — see below)
     unit: RMB/mt                # or USD/bbl for cracks
     enabled: true
   ```

   - **Key** (`my_series_key`) becomes the `product` column — keep it stable.
   - **group** chooses which report section receives the series (existing sections filter on that string).
2. **Pull** (shared venv + `desk_core` / `blpapi`):

   ```powershell
   # First time for a new ticker: longer lookback so history isn’t only 90d
   python scripts/fetch_jlc_cracks.py --lookback-days 365
   ```

3. **Report** — edit `china_fuels/report.py` for the matching section:

   | `group` in YAML | Order tuple | Display map | Section helpers |
   |-----------------|-------------|-------------|-----------------|
   | `cracks` | `CRACK_PRODUCT_ORDER` | `PRODUCT_DISPLAY` | `cracks_scorecard` / `cracks_html` / `cracks_figure` |
   | `export_arb` | `EXPORT_ARB_ORDER` | `PRODUCT_DISPLAY` | `export_arb_*` |
   | `guided` | `GUIDED_ORDER` | `PRODUCT_DISPLAY` | `guided_*` |

   Checklist:
   - [ ] Append key to the right `*_ORDER` tuple.
   - [ ] Add a short label in `PRODUCT_DISPLAY`.
   - [ ] Update the section **footnote** in `*_html` if DES / tickers changed.
   - [ ] Titles in `*_figure` / HTML `<h3>` if the section scope changed (e.g. gas-only → gas+diesel).

4. **Check**:

   ```powershell
   python report.py --save-only
   ```

### New `group` (new email section)

If the series doesn’t fit cracks / export_arb / guided:

1. Use a new `group:` string in `jlc_cracks.yaml`.
2. In `report.py` `build_html`: `filter_group(bbg, "your_group")`, scorecard, HTML block, chart.
3. Reuse `_bbg_figure` / `_bbg_scorecard_html` — same pattern as export arb.

---

## Renaming a product key

Landing tables upsert on `(source, ticker, date)` for BBG and `(source, product, date)` for SunSirs. Renaming the **config key** leaves old `product` values in parquet unless you migrate.

- Prefer **new keys** for new concepts.
- If you must rename: map old → new in `oil_data_ingest` store `load_*` **and** in `report.py` `load_*` (see `shandong_guided` → `shandong_guided_gasoline`).

---

## Ops checklist

- [ ] Config enabled in `oil_data_ingest`
- [ ] One successful fetch into parquet
- [ ] Report order + display + footnotes
- [ ] `python report.py --save-only` looks right
- [ ] Next weekday `run_daily.bat` will pick it up automatically (no bat change)

**Stale BBG:** if Bloomberg fails, the email still sends with a red **STALLED BBG DATA** banner (`--bbg-fetch-failed` from `run_daily.bat`). Fix the pull (usually `Coding\.venv` + `blpapi`), don’t patch paths into the email footnote.
