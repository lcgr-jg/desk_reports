"""
China fuels daily — SunSirs spots + JLC/BBG (cracks, export arb, guided).

Reads landing tables from sibling oil_data_ingest (no scrape / no BBG here).

Usage (from china_fuels/ or via run_daily.bat):
  python report.py --save-only
  python report.py
"""

from __future__ import annotations

import argparse
import base64
import logging
import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
CODING = REPO.parent
sys.path.insert(0, str(REPO))
# oil_data_ingest on path if we ever recompute nets; landing parquet already has price_net.
sys.path.insert(0, str(CODING / "oil_data_ingest"))

from incentives import (  # noqa: E402
    CHART_GROUPS,
    ETHYLENE_ID_NOTE,
    data_quality_table,
    incentive_figures,
    incentive_scorecard,
)
from sender import send_email  # noqa: E402

DEFAULT_PRICES = (
    CODING / "oil_data_ingest" / "data" / "processed" / "sunsirs" / "prices.parquet"
)
DEFAULT_HISTORY = (
    CODING
    / "oil_data_ingest"
    / "data"
    / "processed"
    / "sunsirs"
    / "benchmark_history.parquet"
)
DEFAULT_CRACKS = (
    CODING / "oil_data_ingest" / "data" / "processed" / "jlc" / "cracks.parquet"
)
SAVE_DIR = HERE / "scratch"
# Email charts: full ~10y history is too dense; scorecards still use latest prints.
CHART_LOOKBACK_DAYS = 730

CRACK_PRODUCT_ORDER = ("gasoline", "diesel")
EXPORT_ARB_ORDER = (
    "soe_gas_arb",
    "indie_gas_arb",
    "soe_diesel_arb",
    "indie_diesel_arb",
)
GUIDED_ORDER = ("shandong_guided_gasoline", "shandong_guided_diesel")

# Short labels for scorecard rows (product keys stay stable in the parquet).
PRODUCT_DISPLAY = {
    "gasoline": "gasoline",
    "diesel": "diesel",
    "fuel_oil": "fuel_oil",
    "lpg": "lpg",
    "soe_gas_arb": "SOE gas arb",
    "indie_gas_arb": "Indie gas arb",
    "soe_diesel_arb": "SOE diesel arb",
    "indie_diesel_arb": "Indie diesel arb",
    "shandong_guided_gasoline": "Shandong guided gas",
    "shandong_guided_diesel": "Shandong guided diesel",
    # Legacy key before rename — still map if an old parquet slips through.
    "shandong_guided": "Shandong guided gas",
}

# First weeks: you only. Add teammates later as a comma-separated list.
RECIPIENTS = "luiscarlos.gaitan@jainglobal.com"
RECIPIENTS_CC: str | None = None
FROM_ADDRESS = "oil.research.desk@jainglobal.com"

PRODUCT_ORDER = ("gasoline", "diesel", "fuel_oil", "lpg")

_EMAIL_CSS = """
<style>
* { box-sizing: border-box; }
body {
  font-family: Calibri, Arial, sans-serif;
  margin: 0; padding: 20px;
  background: #ffffff; color: #1a1a2e;
  font-size: 13px; max-width: 920px;
}
h1 { font-size: 17px; margin: 0 0 4px 0; color: #1a1a2e; }
h2 { font-size: 13px; margin: 0 0 14px 0; font-weight: normal; color: #555; }
h3 { font-size: 14px; margin: 18px 0 8px 0; color: #1a1a2e; }
p.headline { font-size: 14px; margin: 0 0 14px 0; line-height: 1.35; }
p.footnote { font-size: 11px; color: #666; margin: 6px 0 0 0; }
div.alert-stale {
  background: #fdecea; border: 1px solid #b00020; color: #8a0018;
  padding: 10px 12px; margin: 0 0 14px 0; font-size: 13px; line-height: 1.35;
}
div.alert-stale strong { color: #b00020; }
table.score {
  border-collapse: collapse; width: 100%;
  font-size: 12px; margin: 0 0 8px 0;
  table-layout: auto;
}
table.score th, table.score td {
  border: 1px solid #d0d0d0; padding: 5px 7px; text-align: right;
  vertical-align: middle; white-space: nowrap;
}
table.score th { background: #f3f3f6; text-align: center; }
table.score td.left, table.score th.left { text-align: left; }
table.score td.pos { color: #0a7a2f; }
table.score td.neg { color: #b00020; }
table.score td.stale {
  color: #b00020; font-size: 11px; text-align: left; white-space: normal;
}
table.score td.driver {
  text-align: left; font-size: 11px; white-space: normal; max-width: 220px;
}
.section.chart { margin: 10px 0 16px 0; }
hr.divider { border: none; border-top: 1px solid #ddd; margin: 18px 0; }
</style>
"""


def _silence_loggers() -> None:
    for name in ("plotly", "kaleido", "urllib3", "httpx"):
        logging.getLogger(name).setLevel(logging.WARNING)


def bbg_staleness(
    bbg: pd.DataFrame,
    *,
    fetch_failed: bool = False,
    max_age_hours: float = 20.0,
) -> tuple[bool, str]:
    """
    Decide whether to show the red stalled-BBG banner.

    True if the pre-report Bloomberg pull failed, the landing table is empty,
    or the newest fetched_at is older than max_age_hours.
    """
    today = pd.Timestamp.today().normalize()
    if fetch_failed:
        if bbg.empty or "fetched_at" not in bbg.columns:
            return True, (
                "Bloomberg refresh failed before send. BBG sections below may be "
                "missing or carried forward from an older landing table."
            )
        fetched = pd.to_datetime(bbg["fetched_at"], utc=True).max()
        as_of = pd.to_datetime(bbg["date"]).max()
        return True, (
            f"Bloomberg refresh failed before send. Showing last successful pull "
            f"(fetched {fetched.tz_convert('UTC').strftime('%Y-%m-%d %H:%M')} UTC; "
            f"latest print date {pd.Timestamp(as_of):%Y-%m-%d})."
        )
    if bbg.empty:
        return True, (
            "BBG landing table missing or empty — cracks / export arb / guided "
            "are stalled. Run oil_data_ingest scripts/fetch_jlc_cracks.py."
        )
    if "fetched_at" not in bbg.columns:
        return True, "BBG landing table has no fetched_at — treat series as stalled."
    fetched = pd.to_datetime(bbg["fetched_at"], utc=True).max()
    age_h = (pd.Timestamp.now(tz="UTC") - fetched).total_seconds() / 3600.0
    # Skip age alarm on weekends for weekday-only jobs (still warn if >3d old).
    if age_h > max_age_hours:
        as_of = pd.to_datetime(bbg["date"]).max()
        weekend = today.dayofweek >= 5
        if weekend and age_h < 72:
            return False, ""
        return True, (
            f"BBG data looks stalled: last fetch "
            f"{fetched.tz_convert('UTC').strftime('%Y-%m-%d %H:%M')} UTC "
            f"({age_h:.0f}h ago); latest print date {pd.Timestamp(as_of):%Y-%m-%d}."
        )
    return False, ""


def stale_banner_html(message: str) -> str:
    return (
        '<div class="alert-stale"><strong>STALLED BBG DATA</strong> — '
        f"{message}</div>"
    )


def load_prices(
    path: Path,
    *,
    history_path: Path | None = DEFAULT_HISTORY,
) -> pd.DataFrame:
    """
    Load SunSirs spots for the report.

    Prefers unified daily + 100ppi /dj/ history (daily wins on overlap). Falls
    back to daily parquet alone if the history file is missing. Strips weekend
    carry-forward rows and attaches price_net so incentives work on history.
    """
    if not path.exists():
        raise FileNotFoundError(
            f"Missing landing table: {path}\n"
            "Run oil_data_ingest scripts/fetch_sunsirs.py first."
        )

    hist = history_path if history_path and history_path.exists() else None
    if hist is not None:
        from oil_data_ingest.sunsirs.normalize import attach_net_prices
        from oil_data_ingest.sunsirs.pipeline import load_config
        from oil_data_ingest.sunsirs.unify import load_unified_prices

        cfg = load_config()
        df = load_unified_prices(config=cfg, prices_path=path, history_path=hist)
        # Drop /dj/ weekend carry-forwards so DoD / flat-session checks stay clean.
        if "is_weekend" in df.columns:
            weekend = df["is_weekend"].eq(True)
            df = df.loc[~weekend].copy()
        df = attach_net_prices(df, cfg)
        source_note = "unified daily+history"
    else:
        df = pd.read_parquet(path)
        source_note = "daily only (no history parquet)"

    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values(["product", "date"]).reset_index(drop=True)
    df.attrs["sunsirs_source_note"] = source_note
    return df


def window_for_charts(
    prices: pd.DataFrame,
    *,
    lookback_days: int = CHART_LOOKBACK_DAYS,
) -> pd.DataFrame:
    """Keep the last lookback_days relative to the newest print (for email charts)."""
    if prices.empty:
        return prices
    latest = pd.to_datetime(prices["date"]).max()
    start = latest - pd.Timedelta(days=lookback_days)
    return prices.loc[pd.to_datetime(prices["date"]) >= start].copy()


def load_cracks(path: Path) -> pd.DataFrame:
    """Optional — report still sends if the BBG landing file is missing."""
    if not path.exists():
        return pd.DataFrame()
    df = pd.read_parquet(path)
    df["date"] = pd.to_datetime(df["date"])
    if "group" not in df.columns:
        df["group"] = "cracks"
    else:
        df["group"] = df["group"].fillna("cracks")
    if "product" in df.columns:
        df["product"] = df["product"].replace(
            {"shandong_guided": "shandong_guided_gasoline"}
        )
    return df.sort_values(["group", "product", "date"]).reset_index(drop=True)


def filter_group(bbg: pd.DataFrame, group: str) -> pd.DataFrame:
    if bbg.empty or "group" not in bbg.columns:
        return pd.DataFrame()
    return bbg.loc[bbg["group"] == group].copy()


def _series_scorecard(
    frame: pd.DataFrame,
    *,
    value_col: str,
    unit_col: str,
    product_order: tuple[str, ...],
    default_unit: str,
) -> pd.DataFrame:
    rows = []
    for product, g in frame.groupby("product", sort=True):
        g = g.sort_values("date")
        last = g.iloc[-1]
        level = float(last[value_col])
        prev = float(g.iloc[-2][value_col]) if len(g) >= 2 else float("nan")
        week = float(g.iloc[-6][value_col]) if len(g) >= 6 else float("nan")
        rows.append(
            {
                "product": product,
                "as_of": last["date"],
                "price": level,
                "unit": last.get(unit_col, default_unit) if unit_col in g.columns else default_unit,
                "dod": level - prev if pd.notna(prev) else float("nan"),
                "dod_pct": (level / prev - 1.0) * 100.0
                if pd.notna(prev) and prev
                else float("nan"),
                "d5": level - week if pd.notna(week) else float("nan"),
                "d5_pct": (level / week - 1.0) * 100.0
                if pd.notna(week) and week
                else float("nan"),
            }
        )
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    cat = pd.Categorical(out["product"], categories=list(product_order), ordered=True)
    out = out.assign(product=cat).sort_values("product").reset_index(drop=True)
    out["product"] = out["product"].astype(str)
    return out


def scorecard(prices: pd.DataFrame) -> pd.DataFrame:
    return _series_scorecard(
        prices,
        value_col="price",
        unit_col="unit",
        product_order=PRODUCT_ORDER,
        default_unit="RMB/mt",
    )


def cracks_scorecard(cracks: pd.DataFrame) -> pd.DataFrame:
    if cracks.empty:
        return pd.DataFrame()
    return _series_scorecard(
        cracks,
        value_col="value",
        unit_col="unit",
        product_order=CRACK_PRODUCT_ORDER,
        default_unit="USD/bbl",
    )


def export_arb_scorecard(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame()
    return _series_scorecard(
        frame,
        value_col="value",
        unit_col="unit",
        product_order=EXPORT_ARB_ORDER,
        default_unit="RMB/mt",
    )


def guided_scorecard(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame()
    return _series_scorecard(
        frame,
        value_col="value",
        unit_col="unit",
        product_order=GUIDED_ORDER,
        default_unit="RMB/mt",
    )


def _display_product(product: str) -> str:
    return PRODUCT_DISPLAY.get(product, product)


def slate_spreads(prices: pd.DataFrame) -> pd.DataFrame:
    wide = (
        prices.pivot_table(index="date", columns="product", values="price", aggfunc="last")
        .sort_index()
    )
    pairs = [
        ("gasoline - diesel", "gasoline", "diesel"),
        ("diesel - fuel_oil", "diesel", "fuel_oil"),
        ("gasoline - lpg", "gasoline", "lpg"),
    ]
    frames = []
    for label, a, b in pairs:
        if a not in wide.columns or b not in wide.columns:
            continue
        s = (wide[a] - wide[b]).dropna()
        if s.empty:
            continue
        level = float(s.iloc[-1])
        prev = float(s.iloc[-2]) if len(s) >= 2 else float("nan")
        frames.append(
            {
                "spread": label,
                "as_of": s.index[-1],
                "level": level,
                "dod": level - prev if pd.notna(prev) else float("nan"),
            }
        )
    return pd.DataFrame(frames)


def _fmt_num(x: float, signed: bool = False) -> str:
    if pd.isna(x):
        return "—"
    return f"{x:+,.2f}" if signed else f"{x:,.2f}"


def _fmt_pct(x: float) -> str:
    if pd.isna(x):
        return "—"
    return f"{x:+.2f}%"


def _delta_class(x: float) -> str:
    if pd.isna(x) or x == 0:
        return ""
    return "pos" if x > 0 else "neg"


def headline(sc: pd.DataFrame) -> str:
    if sc.empty:
        return "No SunSirs prices available."
    as_of = pd.Timestamp(sc["as_of"].max()).strftime("%d %b %Y")
    movers = sc.dropna(subset=["dod"]).copy()
    if movers.empty:
        parts = [
            f"{r.product} {r.price:,.0f}"
            for r in sc.itertuples(index=False)
        ]
        return f"As of {as_of}: " + "; ".join(parts) + " RMB/mt."
    movers["abs_dod"] = movers["dod"].abs()
    top = movers.sort_values("abs_dod", ascending=False).iloc[0]
    sign = "+" if top["dod"] >= 0 else ""
    text = (
        f"As of {as_of}: largest DoD move {top['product']} "
        f"{sign}{top['dod']:.0f} RMB/mt ({_fmt_pct(top['dod_pct'])})"
    )
    by_prod = sc.set_index("product")["price"]
    if {"gasoline", "diesel"}.issubset(by_prod.index):
        text += (
            f"; gasoline {by_prod['gasoline']:,.0f}, "
            f"diesel {by_prod['diesel']:,.0f} RMB/mt."
        )
    else:
        text += "."
    return text


def scorecard_html(sc: pd.DataFrame) -> str:
    rows = []
    for r in sc.itertuples(index=False):
        rows.append(
            "<tr>"
            f'<td class="left">{r.product}</td>'
            f"<td>{pd.Timestamp(r.as_of).strftime('%Y-%m-%d')}</td>"
            f"<td>{_fmt_num(r.price)}</td>"
            f'<td class="{_delta_class(r.dod)}">{_fmt_num(r.dod, signed=True)}</td>'
            f'<td class="{_delta_class(r.dod_pct)}">{_fmt_pct(r.dod_pct)}</td>'
            f'<td class="{_delta_class(r.d5)}">{_fmt_num(r.d5, signed=True)}</td>'
            f'<td class="{_delta_class(r.d5_pct)}">{_fmt_pct(r.d5_pct)}</td>'
            "</tr>"
        )
    body = "\n".join(rows)
    return f"""
<table class="score">
  <thead>
    <tr>
      <th class="left">Product</th><th>As of</th><th>Price</th>
      <th>DoD</th><th>DoD %</th><th>5d</th><th>5d %</th>
    </tr>
  </thead>
  <tbody>
{body}
  </tbody>
</table>
<p class="footnote">Prices in RMB/mt (SunSirs UK spot pages). 5d = vs print 5 sessions earlier on the landing table.</p>
"""


def spreads_html(sp: pd.DataFrame) -> str:
    if sp.empty:
        return "<p class=\"footnote\">Spreads need overlapping product dates.</p>"
    rows = []
    for r in sp.itertuples(index=False):
        rows.append(
            "<tr>"
            f'<td class="left">{r.spread}</td>'
            f"<td>{pd.Timestamp(r.as_of).strftime('%Y-%m-%d')}</td>"
            f"<td>{_fmt_num(r.level)}</td>"
            f'<td class="{_delta_class(r.dod)}">{_fmt_num(r.dod, signed=True)}</td>'
            "</tr>"
        )
    body = "\n".join(rows)
    return f"""
<table class="score">
  <thead>
    <tr>
      <th class="left">Spread</th><th>As of</th><th>Level</th><th>DoD</th>
    </tr>
  </thead>
  <tbody>
{body}
  </tbody>
</table>
<p class="footnote">Simple slate spreads in RMB/mt — not a full crack (no crude, no FX).</p>
"""


def _fmt_d5_cell(r) -> str:
    """5-session change or n/a (N days) until enough history."""
    label = getattr(r, "d5_label", None)
    if label:
        return str(label)
    return (
        f'<span class="{_delta_class(r.d5)}">{_fmt_num(r.d5, signed=True)}</span>'
    )


def _fmt_pctile_cell(r) -> str:
    """Rolling percentile or n/a (N days) until 60 prints."""
    label = getattr(r, "pctile_label", None)
    if label:
        return str(label)
    if pd.isna(r.pctile):
        return "—"
    return f"{r.pctile:.0f}%"


def incentives_html(sc: pd.DataFrame) -> str:
    """HTML scorecard for gasoline vs petchem incentive spreads (net RMB/mt)."""
    if sc.empty:
        return (
            "<p class=\"footnote\">Incentive spreads need SunSirs net prices for "
            "gasoline / naphtha / petchems — run "
            "<code>oil_data_ingest/scripts/fetch_sunsirs.py</code>.</p>"
        )
    rows = []
    for r in sc.itertuples(index=False):
        as_of = (
            pd.Timestamp(r.as_of).strftime("%Y-%m-%d")
            if pd.notna(r.as_of)
            else "—"
        )
        stale = getattr(r, "stale", None)
        stale_cell = (
            f'<td class="stale">{stale}</td>' if stale else "<td></td>"
        )
        driver = getattr(r, "driver", None) or "—"
        rows.append(
            "<tr>"
            f'<td class="left">{r.spread}</td>'
            f"<td>{as_of}</td>"
            f"<td>{_fmt_num(r.level)}</td>"
            f'<td class="{_delta_class(r.dod)}">{_fmt_num(r.dod, signed=True)}</td>'
            f'<td class="driver">{driver}</td>'
            f"<td>{_fmt_d5_cell(r)}</td>"
            f"<td>{_fmt_pctile_cell(r)}</td>"
            f"{stale_cell}"
            "</tr>"
        )
    body = "\n".join(rows)
    return f"""
<table class="score">
  <thead>
    <tr>
      <th class="left">Spread</th><th>As of</th><th>Net RMB/mt</th>
      <th>DoD</th><th class="left">Driver</th><th>5d chg</th><th>%ile</th>
      <th class="left">Stale inputs</th>
    </tr>
  </thead>
  <tbody>
{body}
  </tbody>
</table>
<p class="footnote">Sign vs gasoline: <strong>positive = petchem favoured</strong>
(PX vs gasoline ≡ (PX−naphtha)−(gasoline−naphtha)). Driver = each leg's contribution
to DoD (coeff × Δprint). Net: strip 13% VAT; CT only on gasoline/naphtha.
5d chg / %ile: <code>n/a (N days)</code> until 6 / 60 sessions. Scoreboard bars are
DoD (neutral colour; excludes PP−propylene and PTA−0.655×PX).
{ETHYLENE_ID_NOTE}</p>
"""

def data_quality_html(dq: pd.DataFrame) -> str:
    """Compact data-quality grid for incentive input products."""
    if dq is None or dq.empty:
        return "<p class=\"footnote\">No data-quality rows.</p>"
    rows = []
    for r in dq.itertuples(index=False):
        last = (
            pd.Timestamp(r.last_date).strftime("%Y-%m-%d")
            if pd.notna(r.last_date)
            else "—"
        )
        age = "—" if pd.isna(r.age_days) else f"{int(r.age_days)}"
        stale = r.stale or ""
        stale_td = f'<td class="stale">{stale}</td>' if stale else "<td></td>"
        rows.append(
            "<tr>"
            f'<td class="left">{r.product}</td>'
            f"<td>{last}</td>"
            f"<td>{age}</td>"
            f"<td>{int(r.sessions)}</td>"
            f"<td>{int(r.flat_sessions)}</td>"
            f"{stale_td}"
            "</tr>"
        )
    body = "\n".join(rows)
    return f"""
<table class="score">
  <thead>
    <tr>
      <th class="left">Product</th><th>Last print</th><th>Age (d)</th>
      <th>Sessions</th><th>Flat</th><th class="left">Flag</th>
    </tr>
  </thead>
  <tbody>
{body}
  </tbody>
</table>
<p class="footnote">Data-quality grid for incentive legs. Flag if age ≥5d or flat ≥5 sessions.</p>
"""


def fig_to_img_tag(fig: go.Figure, width: int = 860, height: int = 360) -> str:
    img_bytes = fig.to_image(format="png", width=width, height=height, scale=2)
    b64 = base64.b64encode(img_bytes).decode("utf-8")
    return (
        f'<img src="data:image/png;base64,{b64}" '
        f'width="{width}" style="max-width:100%;display:block;">'
    )


def levels_figure(prices: pd.DataFrame) -> go.Figure:
    # No markers: 2y lookback is too dense for email PNGs.
    fig = px.line(
        prices,
        x="date",
        y="price",
        color="product",
        markers=False,
        category_orders={"product": [p for p in PRODUCT_ORDER if p in set(prices["product"])]},
        title="SunSirs China fuel spots",
        labels={"price": "RMB/mt", "date": "Date", "product": "Product"},
    )
    fig.update_layout(
        legend_title_text="",
        margin=dict(l=40, r=20, t=50, b=40),
        template="plotly_white",
    )
    return fig


def _bbg_figure(
    frame: pd.DataFrame,
    *,
    title: str,
    y_label: str,
    product_order: tuple[str, ...],
    zero_line: bool = False,
) -> go.Figure | None:
    if frame.empty:
        return None
    latest = frame["date"].max()
    window = frame[frame["date"] >= latest - pd.Timedelta(days=120)].copy()
    window["series"] = window["product"].map(_display_product)
    order = [_display_product(p) for p in product_order if p in set(frame["product"])]
    fig = px.line(
        window,
        x="date",
        y="value",
        color="series",
        markers=True,
        category_orders={"series": order},
        title=title,
        labels={"value": y_label, "date": "Date", "series": ""},
    )
    fig.update_layout(
        legend_title_text="",
        margin=dict(l=40, r=20, t=50, b=40),
        template="plotly_white",
    )
    if zero_line:
        fig.add_hline(y=0, line_width=1, line_dash="dot", line_color="#888")
    return fig


def cracks_figure(cracks: pd.DataFrame) -> go.Figure | None:
    return _bbg_figure(
        cracks,
        title="JLC indie refinery cracks (USD/bbl)",
        y_label="USD/bbl",
        product_order=CRACK_PRODUCT_ORDER,
        zero_line=True,
    )


def export_arb_figure(frame: pd.DataFrame) -> go.Figure | None:
    return _bbg_figure(
        frame,
        title="Gasoline / diesel export arb (RMB/mt)",
        y_label="RMB/mt",
        product_order=EXPORT_ARB_ORDER,
        zero_line=True,
    )


def guided_figure(frame: pd.DataFrame) -> go.Figure | None:
    return _bbg_figure(
        frame,
        title="Shandong guided retail prices (RMB/mt)",
        y_label="RMB/mt",
        product_order=GUIDED_ORDER,
        zero_line=False,
    )


def _bbg_scorecard_html(
    sc: pd.DataFrame,
    *,
    empty_note: str,
    value_header: str,
    footnote: str,
) -> str:
    if sc.empty:
        return f'<p class="footnote">{empty_note}</p>'
    rows = []
    for r in sc.itertuples(index=False):
        rows.append(
            "<tr>"
            f'<td class="left">{_display_product(r.product)}</td>'
            f"<td>{pd.Timestamp(r.as_of).strftime('%Y-%m-%d')}</td>"
            f"<td>{_fmt_num(r.price)}</td>"
            f'<td class="{_delta_class(r.dod)}">{_fmt_num(r.dod, signed=True)}</td>'
            f'<td class="{_delta_class(r.dod_pct)}">{_fmt_pct(r.dod_pct)}</td>'
            f'<td class="{_delta_class(r.d5)}">{_fmt_num(r.d5, signed=True)}</td>'
            f'<td class="{_delta_class(r.d5_pct)}">{_fmt_pct(r.d5_pct)}</td>'
            "</tr>"
        )
    body = "\n".join(rows)
    return f"""
<table class="score">
  <thead>
    <tr>
      <th class="left">Series</th><th>As of</th><th>{value_header}</th>
      <th>DoD</th><th>DoD %</th><th>5d</th><th>5d %</th>
    </tr>
  </thead>
  <tbody>
{body}
  </tbody>
</table>
<p class="footnote">{footnote}</p>
"""


def cracks_html(sc: pd.DataFrame) -> str:
    return _bbg_scorecard_html(
        sc,
        empty_note=(
            "JLC cracks missing — run "
            "<code>oil_data_ingest/scripts/fetch_jlc_cracks.py</code>."
        ),
        value_header="USD/bbl",
        footnote=(
            "JLC via Bloomberg: ex-refinery after tax − mainstream imported crude "
            "(CHPZIRGC / CHPZIRDC Index). Indie refineries, main imported grades."
        ),
    )


def export_arb_html(sc: pd.DataFrame) -> str:
    return _bbg_scorecard_html(
        sc,
        empty_note=(
            "Export arb series missing — run "
            "<code>oil_data_ingest/scripts/fetch_jlc_cracks.py</code>."
        ),
        value_header="RMB/mt",
        footnote=(
            "Export arb (RMB/mt): gasoline SOE CHPZSOGA / indie CHPZIRGA; "
            "diesel SOE CHPZSODA / indie CHPZIRDA. "
            "Gas: FOB Singapore − (Guangzhou ex-ref / FOB East China) after tax."
        ),
    )


def guided_html(sc: pd.DataFrame) -> str:
    return _bbg_scorecard_html(
        sc,
        empty_note=(
            "Guided price series missing — run "
            "<code>oil_data_ingest/scripts/fetch_jlc_cracks.py</code>."
        ),
        value_header="RMB/mt",
        footnote=(
            "Shandong guided retail standard (RMB/mt): gasoline CNNDGPSD, "
            "diesel CNNDDPSD — administered / guided prints (often read as local "
            "price-cap references)."
        ),
    )


def spreads_figure(prices: pd.DataFrame) -> go.Figure | None:
    wide = (
        prices.pivot_table(index="date", columns="product", values="price", aggfunc="last")
        .sort_index()
    )
    series = {}
    if {"gasoline", "diesel"}.issubset(wide.columns):
        series["gasoline - diesel"] = wide["gasoline"] - wide["diesel"]
    if {"diesel", "fuel_oil"}.issubset(wide.columns):
        series["diesel - fuel_oil"] = wide["diesel"] - wide["fuel_oil"]
    if {"gasoline", "lpg"}.issubset(wide.columns):
        series["gasoline - lpg"] = wide["gasoline"] - wide["lpg"]
    if not series:
        return None
    long = (
        pd.DataFrame(series)
        .reset_index()
        .melt(id_vars="date", var_name="spread", value_name="rmb_mt")
        .dropna()
    )
    fig = px.line(
        long,
        x="date",
        y="rmb_mt",
        color="spread",
        markers=False,
        title="Fuel slate spreads",
        labels={"rmb_mt": "RMB/mt", "date": "Date", "spread": "Spread"},
    )
    fig.update_layout(
        legend_title_text="",
        margin=dict(l=40, r=20, t=50, b=40),
        template="plotly_white",
    )
    return fig


def build_html(
    prices: pd.DataFrame,
    bbg: pd.DataFrame,
    *,
    bbg_fetch_failed: bool = False,
    chart_lookback_days: int = CHART_LOOKBACK_DAYS,
) -> tuple[str, str]:
    # Keep classic fuels scorecard/levels unchanged; petchems feed incentives only.
    fuels = prices.loc[prices["product"].isin(PRODUCT_ORDER)].copy()
    sc = scorecard(fuels)
    sp = slate_spreads(fuels)
    inc = incentive_scorecard(prices)
    dq = data_quality_table(prices)
    cracks = filter_group(bbg, "cracks")
    export_arb = filter_group(bbg, "export_arb")
    guided = filter_group(bbg, "guided")
    csc = cracks_scorecard(cracks)
    esc = export_arb_scorecard(export_arb)
    gsc = guided_scorecard(guided)
    as_of = pd.Timestamp(sc["as_of"].max()) if not sc.empty else pd.Timestamp.today()
    stale, stale_msg = bbg_staleness(bbg, fetch_failed=bbg_fetch_failed)
    subject = f"China fuels spots | {as_of:%d %b %Y}"
    if stale:
        subject = f"[STALE BBG] {subject}"
    alert = stale_banner_html(stale_msg) if stale else ""

    # Charts use a lookback window; scorecards above still see full history's latest.
    chart_prices = window_for_charts(prices, lookback_days=chart_lookback_days)
    chart_fuels = chart_prices.loc[chart_prices["product"].isin(PRODUCT_ORDER)].copy()
    lookback_note = (
        f"SunSirs charts show the last {chart_lookback_days} days "
        f"(weekend carry-forwards excluded)."
    )

    img_levels = img_spreads = img_cracks = img_arb = img_guided = ""
    incentive_chart_blocks: list[str] = []
    chart_note = ""
    try:
        img_levels = fig_to_img_tag(levels_figure(chart_fuels))
        fig_sp = spreads_figure(chart_fuels)
        img_spreads = fig_to_img_tag(fig_sp) if fig_sp is not None else ""
        fig_cr = cracks_figure(cracks)
        img_cracks = fig_to_img_tag(fig_cr) if fig_cr is not None else ""
        fig_arb = export_arb_figure(export_arb)
        img_arb = fig_to_img_tag(fig_arb) if fig_arb is not None else ""
        fig_g = guided_figure(guided)
        img_guided = fig_to_img_tag(fig_g) if fig_g is not None else ""

        # Swing-point incentive charts (scoreboard + reformer / FCC / C4 / …).
        # Per-chart try/except so one kaleido failure does not drop the rest.
        figs = incentive_figures(chart_prices)
        for gid, title, _labels, _zero in CHART_GROUPS:
            fig = figs.get(gid)
            if fig is None:
                note = (
                    f"<p class=\"footnote\">{ETHYLENE_ID_NOTE}</p>"
                    if gid == "cracker"
                    else (
                        "<p class=\"footnote\">No overlapping history to chart for this "
                        "swing (check data-quality grid / stale inputs).</p>"
                    )
                )
                incentive_chart_blocks.append(f"<h3>{title}</h3>\n{note}")
                continue
            try:
                h = 400 if gid == "scoreboard" else 360
                tag = fig_to_img_tag(fig, width=860, height=h)
                incentive_chart_blocks.append(
                    f"<h3>{title}</h3>\n<div class=\"section chart\">{tag}</div>"
                )
            except Exception as exc:
                incentive_chart_blocks.append(
                    f"<h3>{title}</h3>\n"
                    f"<p class=\"footnote\">Chart skipped "
                    f"({type(exc).__name__}: {exc}).</p>"
                )
    except Exception as exc:  # kaleido / chrome headless can fail on some desktops
        chart_note = f"<p class=\"footnote\">Charts skipped ({type(exc).__name__}: {exc}).</p>"

    incentive_charts_html = "\n".join(incentive_chart_blocks)
    sunsirs_note = prices.attrs.get("sunsirs_source_note", "daily landing table")

    body = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">{_EMAIL_CSS}</head><body>
<h1>China fuel spots — SunSirs + JLC / BBG</h1>
<h2>Daily desk note &middot; data through {as_of:%d %b %Y}</h2>
{alert}
<p class="headline">{headline(sc)}</p>

<h3>SunSirs scorecard (RMB/mt)</h3>
{scorecard_html(sc)}

<hr class="divider" />

<h3>Levels</h3>
<div class="section chart">{img_levels}</div>

<h3>Slate spreads</h3>
{spreads_html(sp)}
<div class="section chart">{img_spreads}</div>

<hr class="divider" />

<h3>Gasoline vs petchem incentives (net RMB/mt)</h3>
{incentives_html(inc)}
{incentive_charts_html}
<h3>Data-quality grid</h3>
{data_quality_html(dq)}

<hr class="divider" />

<h3>JLC indie refinery cracks (USD/bbl)</h3>
{cracks_html(csc)}
<div class="section chart">{img_cracks}</div>

<hr class="divider" />

<h3>Export arb — gasoline / diesel (RMB/mt)</h3>
{export_arb_html(esc)}
<div class="section chart">{img_arb}</div>

<hr class="divider" />

<h3>Shandong guided retail — gasoline / diesel (RMB/mt)</h3>
{guided_html(gsc)}
<div class="section chart">{img_guided}</div>
{chart_note}

<p class="footnote">Sources: SunSirs UK daily spots + 100ppi /dj/ history
({sunsirs_note}); Bloomberg / JLC (indie cracks, export arb, Shandong guided
retail). {lookback_note} Report reads local landing tables only — it does not
scrape or call Bloomberg at send time.</p>
</body></html>"""
    return body, subject


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="China fuels daily HTML report")
    parser.add_argument(
        "--prices",
        type=Path,
        default=DEFAULT_PRICES,
        help="Path to sunsirs prices.parquet (daily)",
    )
    parser.add_argument(
        "--history",
        type=Path,
        default=DEFAULT_HISTORY,
        help="Path to sunsirs benchmark_history.parquet (100ppi /dj/)",
    )
    parser.add_argument(
        "--cracks",
        type=Path,
        default=DEFAULT_CRACKS,
        help="Path to jlc/cracks.parquet (cracks + export_arb + guided)",
    )
    parser.add_argument(
        "--chart-lookback-days",
        type=int,
        default=CHART_LOOKBACK_DAYS,
        help="SunSirs chart window in days (default 730 ≈ 2y)",
    )
    parser.add_argument(
        "--save-only",
        action="store_true",
        help="Write HTML under scratch/; do not email",
    )
    parser.add_argument(
        "--bbg-fetch-failed",
        action="store_true",
        help="Pre-report Bloomberg pull failed — still send, with red stalled banner",
    )
    args = parser.parse_args(argv)

    _silence_loggers()
    prices_path = args.prices.resolve()
    history_path = args.history.resolve()
    cracks_path = args.cracks.resolve()
    prices = load_prices(prices_path, history_path=history_path)
    bbg = load_cracks(cracks_path)
    print(
        f"Loaded {len(prices)} spot rows "
        f"({prices.attrs.get('sunsirs_source_note', '?')}) "
        f"from {prices_path}",
        flush=True,
    )
    print(f"Loaded {len(bbg)} BBG rows from {cracks_path}", flush=True)
    if not bbg.empty and "group" in bbg.columns:
        print(f"  groups: {bbg.groupby('group').size().to_dict()}", flush=True)
    stale, stale_msg = bbg_staleness(bbg, fetch_failed=args.bbg_fetch_failed)
    if stale:
        print(f"STALE BBG WARNING: {stale_msg}", flush=True)

    body, subject = build_html(
        prices,
        bbg,
        bbg_fetch_failed=args.bbg_fetch_failed,
        chart_lookback_days=args.chart_lookback_days,
    )

    SAVE_DIR.mkdir(parents=True, exist_ok=True)
    as_of = pd.to_datetime(prices["date"]).max().strftime("%Y%m%d")
    out = SAVE_DIR / f"china_fuels_{as_of}.html"
    out.write_text(body, encoding="utf-8")
    print(f"Wrote {out}", flush=True)

    if args.save_only:
        return 0

    ok, detail = send_email(
        recipients=RECIPIENTS,
        subject=subject,
        body=body,
        from_address=FROM_ADDRESS,
        recipients_cc=RECIPIENTS_CC,
    )
    if ok:
        print(f"Email sent to {RECIPIENTS} ({detail})", flush=True)
        return 0
    print(f"ERROR: email failed: {detail}", flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
