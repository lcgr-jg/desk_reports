# desk_reports

Scheduled desk emails that **read** landing tables from other repos (e.g. `oil_data_ingest`).
No scraping here — keep ingest and narrative separate.

## Layout

```
desk_reports/
  sender.py                 # shared Kafka email helper
  china_fuels/              # SunSirs + JLC/BBG China fuels daily
    report.py
    run_daily.bat
    ADDING_SERIES.md        # how to add SunSirs / BBG series
    scratch/                # --save-only HTML copies
```

See **[china_fuels/ADDING_SERIES.md](china_fuels/ADDING_SERIES.md)** for adding products or Bloomberg tickers.

## China fuels (daily)

Reads from `oil_data_ingest`:
- `data/processed/sunsirs/prices.parquet` (SunSirs spots)
- `data/processed/jlc/cracks.parquet` (BBG: cracks USD/bbl; gas/diesel export arb + Shandong guided RMB/mt)

```powershell
cd desk_reports\china_fuels
python report.py --save-only   # write HTML only
python report.py               # build + email (you only while testing)
.\run_daily.bat                # refresh SunSirs+BBG then email (Task Scheduler)
```

`run_daily.bat` uses `Coding\.venv` (needs `blpapi`), refreshes ingest, then sends.
If Bloomberg fails it **still emails** with a red **STALLED BBG DATA** banner and
`[STALE BBG]` in the subject. Stale `fetched_at` (>20h on weekdays) also triggers the banner.

**Suggested schedule (local PC time):**

| Job | Time | Where |
|-----|------|--------|
| China fuels (ingest + email) | 09:30 weekdays | `china_fuels\run_daily.bat` |

Optional: keep `oil_data_ingest\scripts\run_morning.bat` @ 09:20 as a backup pull.
Task name example: `desk_reports\china_fuels_weekdays`.

## Setup

```powershell
cd desk_reports
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Or point Task Scheduler at the shared `Coding\.venv` if it already has plotly/kaleido/confluent-kafka.
