"""
Gasoline vs petchem incentive spreads on SunSirs net-realised RMB/mt.

Sign convention for spreads vs gasoline: positive = petchem favoured.
Reformer also charts PX−naphtha and gasoline−naphtha as a paired slate.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import pandas as pd
import plotly.graph_objects as go

SpreadBuilder = Callable[[pd.DataFrame], pd.Series]


@dataclass(frozen=True)
class SpreadSpec:
    """One incentive series with DoD driver coefficients."""

    label: str
    builder: SpreadBuilder
    # product -> weight in the spread (for driver attribution).
    coeffs: dict[str, float]
    in_table: bool = True
    in_scoreboard: bool = False


def _legs(coeffs: dict[str, float]) -> tuple[str, ...]:
    return tuple(coeffs.keys())


# Table + chart series. Scoreboard uses a subset (DoD bars).
SPREAD_SPECS: list[SpreadSpec] = [
    SpreadSpec(
        "PX − naphtha",
        lambda w: w["px"] - w["naphtha"],
        {"px": 1.0, "naphtha": -1.0},
    ),
    SpreadSpec(
        "gasoline − naphtha",
        lambda w: w["gasoline"] - w["naphtha"],
        {"gasoline": 1.0, "naphtha": -1.0},
    ),
    SpreadSpec(
        # ≡ (PX−naphtha) − (gasoline−naphtha)
        "PX vs gasoline",
        lambda w: w["px"] - w["gasoline"],
        {"px": 1.0, "gasoline": -1.0},
        in_scoreboard=True,
    ),
    SpreadSpec(
        "xylene − gasoline",
        lambda w: w["mixed_xylene"] - w["gasoline"],
        {"mixed_xylene": 1.0, "gasoline": -1.0},
        in_scoreboard=True,
    ),
    SpreadSpec(
        "toluene − gasoline",
        lambda w: w["toluene"] - w["gasoline"],
        {"toluene": 1.0, "gasoline": -1.0},
        in_scoreboard=True,
    ),
    SpreadSpec(
        "MTBE − gasoline",
        lambda w: w["mtbe"] - w["gasoline"],
        {"mtbe": 1.0, "gasoline": -1.0},
        in_scoreboard=True,
    ),
    SpreadSpec(
        "propylene − gasoline",
        lambda w: w["propylene"] - w["gasoline"],
        {"propylene": 1.0, "gasoline": -1.0},
        in_scoreboard=True,
    ),
    SpreadSpec(
        "ethylene − naphtha",
        lambda w: w["ethylene"] - w["naphtha"],
        {"ethylene": 1.0, "naphtha": -1.0},
    ),
    SpreadSpec(
        "PP − propylene",
        lambda w: w["pp"] - w["propylene"],
        {"pp": 1.0, "propylene": -1.0},
    ),
    SpreadSpec(
        "PTA − 0.655×PX",
        lambda w: w["pta"] - 0.655 * w["px"],
        {"pta": 1.0, "px": -0.655},
    ),
]

# Chart groups: (id, title, spread labels or special, zero_line).
# Cracker charts butadiene net level (co-product), not a gasoline spread.
CHART_GROUPS: list[tuple[str, str, tuple[str, ...] | str, bool]] = [
    ("scoreboard", "Scoreboard — DoD change", (), False),
    (
        "reformer_naphtha",
        "Reformer — PX−naphtha vs gasoline−naphtha",
        ("PX − naphtha", "gasoline − naphtha"),
        False,
    ),
    (
        "reformer_aromatics",
        "Reformer — xylene / toluene − gasoline",
        ("xylene − gasoline", "toluene − gasoline"),
        True,
    ),
    (
        "fcc_propylene",
        "FCC / propylene",
        ("propylene − gasoline",),
        False,
    ),
    (
        "c4",
        "C4 — MTBE − gasoline",
        ("MTBE − gasoline",),
        True,
    ),
    (
        "cracker",
        "Cracker — butadiene (co-product net)",
        "butadiene_level",
        False,
    ),
    (
        "downstream",
        "Downstream health",
        ("PP − propylene", "PTA − 0.655×PX"),
        False,
    ),
]

QUALITY_PRODUCTS: tuple[str, ...] = (
    "gasoline",
    "naphtha",
    "px",
    "mixed_xylene",
    "toluene",
    "mtbe",
    "propylene",
    "butadiene",
    "ethylene",
    "pp",
    "pta",
)

# Ethylene: SunSirs UK only exposes prodetail-985, last print 2022-07-23.
# No alternate ethylene product ID found on UK sector/home pages (glycol/oxide
# are derivatives, not monomers). Cracker ethylene−naphtha stays empty.
ETHYLENE_ID_NOTE = (
    "No alternate SunSirs UK ethylene ID found; only prodetail-985 "
    "(last on-page print 2022-07-23). Cracker ethylene−naphtha left empty."
)


def net_price_wide(prices: pd.DataFrame) -> pd.DataFrame:
    """Pivot SunSirs rows to date × product using price_net when available."""
    df = prices.copy()
    df["date"] = pd.to_datetime(df["date"])
    value_col = (
        "price_net"
        if "price_net" in df.columns and df["price_net"].notna().any()
        else "price"
    )
    wide = (
        df.pivot_table(index="date", columns="product", values=value_col, aggfunc="last")
        .sort_index()
    )
    wide.columns = [str(c) for c in wide.columns]
    return wide


def trailing_unchanged_sessions(levels: pd.Series) -> int:
    """Count consecutive trailing prints equal to the latest value."""
    s = levels.dropna()
    if s.empty:
        return 0
    last = float(s.iloc[-1])
    n = 0
    for v in reversed(s.tolist()):
        if abs(float(v) - last) < 1e-9:
            n += 1
        else:
            break
    return n


def input_stale_reason(
    wide: pd.DataFrame,
    products: tuple[str, ...],
    *,
    as_of: pd.Timestamp,
    flat_sessions: int = 5,
    max_age_days: int = 5,
) -> str | None:
    """Return a short stale note if any input leg is flat ≥5 sessions or dated ≥5d."""
    notes: list[str] = []
    for p in products:
        if p not in wide.columns:
            notes.append(f"{p} missing")
            continue
        series = wide[p].dropna()
        if series.empty:
            notes.append(f"{p} missing")
            continue
        last_dt = pd.Timestamp(series.index[-1])
        age = (as_of.normalize() - last_dt.normalize()).days
        if age >= max_age_days:
            notes.append(f"{p} dated {last_dt.date()} ({age}d)")
        flat = trailing_unchanged_sessions(series)
        if flat >= flat_sessions:
            notes.append(f"{p} flat {flat} sessions")
    if not notes:
        return None
    return "; ".join(notes)


def spread_history(wide: pd.DataFrame, builder: SpreadBuilder) -> pd.Series:
    """Evaluate a spread on the net-price wide frame; drop NA."""
    try:
        s = builder(wide)
    except KeyError:
        return pd.Series(dtype=float)
    return s.dropna().sort_index()


def all_spread_histories(wide: pd.DataFrame) -> dict[str, pd.Series]:
    """Map spread label → history series."""
    return {spec.label: spread_history(wide, spec.builder) for spec in SPREAD_SPECS}


def format_dod_drivers(
    wide: pd.DataFrame,
    coeffs: dict[str, float],
) -> str:
    """
    Attribute the latest DoD of a linear spread to each leg.

    For S = Σ c_i * P_i, ΔS ≈ Σ c_i * ΔP_i using the last two aligned prints.
    """
    cols = [p for p in coeffs if p in wide.columns]
    if not cols:
        return "—"
    sub = wide[cols].dropna(how="any")
    if len(sub) < 2:
        return "n/a (<2 days)"
    prev, last = sub.iloc[-2], sub.iloc[-1]
    parts: list[str] = []
    for p, c in coeffs.items():
        if p not in last.index:
            parts.append(f"{p} n/a")
            continue
        d = float(last[p] - prev[p])
        contrib = c * d
        parts.append(f"{p} {contrib:+.0f}")
    return " / ".join(parts)


def summarize_spread(
    history: pd.Series,
    *,
    label: str,
    stale: str | None,
    driver: str,
) -> dict:
    """Level, DoD, 5-session change, percentile, and DoD driver string."""
    n = int(history.shape[0])
    if n == 0:
        return {
            "spread": label,
            "as_of": pd.NaT,
            "level": float("nan"),
            "dod": float("nan"),
            "d5": float("nan"),
            "d5_label": "n/a (0 days)",
            "pctile": float("nan"),
            "pctile_label": "n/a (0 days)",
            "n": 0,
            "stale": stale or "no overlap",
            "driver": driver or "—",
        }

    level = float(history.iloc[-1])
    as_of = pd.Timestamp(history.index[-1])
    dod = float(level - float(history.iloc[-2])) if n >= 2 else float("nan")

    if n >= 6:
        d5 = float(level - float(history.iloc[-6]))
        d5_label = None
    else:
        d5 = float("nan")
        d5_label = f"n/a ({n} days)"

    if n >= 60:
        pctile = float((history <= level).mean() * 100.0)
        pctile_label = None
    else:
        pctile = float("nan")
        pctile_label = f"n/a ({n} days)"

    return {
        "spread": label,
        "as_of": as_of,
        "level": level,
        "dod": dod,
        "d5": d5,
        "d5_label": d5_label,
        "pctile": pctile,
        "pctile_label": pctile_label,
        "n": n,
        "stale": stale,
        "driver": driver,
    }


def incentive_scorecard(prices: pd.DataFrame) -> pd.DataFrame:
    """Build the incentives table (all in_table spreads) with DoD drivers."""
    wide = net_price_wide(prices)
    if wide.empty:
        return pd.DataFrame()

    as_of = pd.Timestamp(wide.index.max())
    rows: list[dict] = []
    for spec in SPREAD_SPECS:
        if not spec.in_table:
            continue
        hist = spread_history(wide, spec.builder)
        stale = input_stale_reason(wide, _legs(spec.coeffs), as_of=as_of)
        driver = format_dod_drivers(wide, spec.coeffs)
        rows.append(
            summarize_spread(hist, label=spec.label, stale=stale, driver=driver)
        )
    return pd.DataFrame(rows)


def data_quality_table(prices: pd.DataFrame) -> pd.DataFrame:
    """Per-product data-quality grid for incentive inputs."""
    wide = net_price_wide(prices)
    if wide.empty:
        return pd.DataFrame()
    as_of = pd.Timestamp(wide.index.max())
    rows = []
    for p in QUALITY_PRODUCTS:
        if p not in wide.columns or wide[p].dropna().empty:
            rows.append(
                {
                    "product": p,
                    "last_date": pd.NaT,
                    "age_days": float("nan"),
                    "sessions": 0,
                    "flat_sessions": 0,
                    "stale": "missing",
                }
            )
            continue
        s = wide[p].dropna()
        last_dt = pd.Timestamp(s.index[-1])
        age = (as_of.normalize() - last_dt.normalize()).days
        flat = trailing_unchanged_sessions(s)
        stale_bits = []
        if age >= 5:
            stale_bits.append(f"dated {age}d")
        if flat >= 5:
            stale_bits.append(f"flat {flat}")
        rows.append(
            {
                "product": p,
                "last_date": last_dt,
                "age_days": age,
                "sessions": int(len(s)),
                "flat_sessions": flat,
                "stale": "; ".join(stale_bits) if stale_bits else "",
            }
        )
    return pd.DataFrame(rows)


def _shared_ylim(
    series_list: list[pd.Series],
    *,
    pad_frac: float = 0.08,
    include_zero: bool = False,
) -> tuple[float, float]:
    """Shared y-limits across a group."""
    vals: list[float] = []
    if include_zero:
        vals.append(0.0)
    for s in series_list:
        if s is not None and not s.empty:
            vals.extend([float(s.min()), float(s.max())])
    if not vals:
        return -1.0, 1.0
    lo, hi = min(vals), max(vals)
    if lo == hi:
        lo, hi = lo - 1.0, hi + 1.0
    pad = (hi - lo) * pad_frac
    return lo - pad, hi + pad


def _plotly_x(values) -> list:
    """Convert an index/array to kaleido-safe python datetimes (not pandas Timestamp)."""
    return [pd.Timestamp(v).to_pydatetime() for v in pd.to_datetime(list(values))]


def _add_percentile_bands(fig: go.Figure, history: pd.Series) -> None:
    """Shade historical 20th–80th percentile once ≥60 prints exist."""
    if history is None or len(history.dropna()) < 60:
        return
    s = history.dropna()
    p20, p80 = float(s.quantile(0.20)), float(s.quantile(0.80))
    # Kaleido/orca reject pandas.Timestamp in shape x0/x1 ("not JSON serializable").
    x0, x1 = _plotly_x([s.index.min(), s.index.max()])
    fig.add_hrect(
        y0=p20,
        y1=p80,
        x0=x0,
        x1=x1,
        line_width=0,
        fillcolor="rgba(100,140,200,0.15)",
        annotation_text="20–80%ile",
        annotation_position="top left",
        annotation_font_size=10,
        annotation_font_color="#668",
    )


def scoreboard_figure(scorecard: pd.DataFrame) -> go.Figure | None:
    """
    Horizontal bar chart of DoD changes (not levels).

    Excludes downstream (PP−propylene, PTA−0.655×PX). Neutral colouring.
    Percentile of the *level* is annotated once ≥60 sessions exist.
    """
    if scorecard is None or scorecard.empty:
        return None
    board_labels = {s.label for s in SPREAD_SPECS if s.in_scoreboard}
    df = scorecard.loc[scorecard["spread"].isin(board_labels)].copy()
    df = df.dropna(subset=["dod"])
    if df.empty:
        return None

    # Preserve SPREAD_SPECS order, then reverse so first item is at top.
    order = [s.label for s in SPREAD_SPECS if s.in_scoreboard]
    df["spread"] = pd.Categorical(df["spread"], categories=order, ordered=True)
    df = df.sort_values("spread").iloc[::-1]

    texts = []
    for r in df.itertuples(index=False):
        t = f"{r.dod:+,.0f}"
        if r.pctile_label is None and pd.notna(r.pctile):
            t += f"  ({r.pctile:.0f}%ile)"
        texts.append(t)

    # Pad x-range so outside bar labels are not clipped by the plot edge.
    xmin = float(df["dod"].min())
    xmax = float(df["dod"].max())
    span = max(abs(xmin), abs(xmax), 1.0)
    pad = span * 0.35

    fig = go.Figure(
        go.Bar(
            x=df["dod"],
            y=df["spread"],
            orientation="h",
            marker_color="#5b6b7c",
            text=texts,
            textposition="outside",
            cliponaxis=False,
            hovertemplate="%{y}<br>DoD %{x:+.1f}<extra></extra>",
        )
    )
    fig.add_vline(x=0, line_width=1, line_dash="dot", line_color="#888")
    # Wide left margin + fixed category ticks so long spread names do not collide.
    fig.update_layout(
        title="Scoreboard — DoD change (neutral; %ile of level once 60 sessions)",
        xaxis_title="DoD net RMB/mt",
        yaxis_title="",
        margin=dict(l=210, r=90, t=50, b=40),
        template="plotly_white",
        height=max(320, 44 * len(df) + 110),
        showlegend=False,
        bargap=0.35,
    )
    fig.update_yaxes(
        automargin=True,
        tickfont=dict(size=11),
        ticklabelposition="outside left",
    )
    fig.update_xaxes(range=[xmin - pad, xmax + pad], automargin=True, zeroline=False)
    return fig


def group_spread_figure(
    histories: dict[str, pd.Series],
    *,
    title: str,
    labels: tuple[str, ...],
    zero_line: bool = False,
) -> go.Figure | None:
    """Multi-line spread chart; optional zero line; shared y within the group."""
    series_list = [histories.get(lab, pd.Series(dtype=float)) for lab in labels]
    usable = [(lab, s) for lab, s in zip(labels, series_list) if s is not None and not s.empty]
    if not usable:
        return None

    ymin, ymax = _shared_ylim([s for _, s in usable], include_zero=zero_line)
    fig = go.Figure()
    for lab, s in usable:
        _add_percentile_bands(fig, s)
    for lab, s in usable:
        fig.add_trace(
            go.Scatter(
                x=_plotly_x(s.index),
                y=[float(v) for v in s.values],
                mode="lines",  # 2y lookback is too dense for markers in email PNGs
                name=lab,
                line=dict(width=2),
            )
        )
    if zero_line:
        fig.add_hline(y=0, line_width=1, line_dash="dot", line_color="#888")
    fig.update_layout(
        title=title,
        xaxis_title="Date",
        yaxis_title="Net RMB/mt",
        yaxis_range=[ymin, ymax],
        legend_title_text="",
        margin=dict(l=50, r=20, t=50, b=40),
        template="plotly_white",
        height=360,
    )
    return fig


def butadiene_level_figure(wide: pd.DataFrame) -> go.Figure | None:
    """Cracker co-product: butadiene net realised level (not vs gasoline)."""
    if "butadiene" not in wide.columns:
        return None
    s = wide["butadiene"].dropna()
    if s.empty:
        return None
    fig = go.Figure(
        go.Scatter(
            x=_plotly_x(s.index),
            y=[float(v) for v in s.values],
            mode="lines",
            name="butadiene (net)",
            line=dict(width=2, color="#5b6b7c"),
        )
    )
    _add_percentile_bands(fig, s)
    ymin, ymax = _shared_ylim([s], include_zero=False)
    fig.update_layout(
        title="Cracker — butadiene co-product (net RMB/mt)",
        xaxis_title="Date",
        yaxis_title="Net RMB/mt",
        yaxis_range=[ymin, ymax],
        margin=dict(l=50, r=20, t=50, b=40),
        template="plotly_white",
        height=360,
        showlegend=False,
    )
    return fig


def incentive_figures(prices: pd.DataFrame) -> dict[str, go.Figure]:
    """Build swing-point charts keyed by group id."""
    wide = net_price_wide(prices)
    if wide.empty:
        return {}
    histories = all_spread_histories(wide)
    sc = incentive_scorecard(prices)
    figs: dict[str, go.Figure] = {}

    for gid, title, labels, zero_line in CHART_GROUPS:
        if gid == "scoreboard":
            fig = scoreboard_figure(sc)
        elif gid == "cracker":
            fig = butadiene_level_figure(wide)
        else:
            assert isinstance(labels, tuple)
            fig = group_spread_figure(
                histories, title=title, labels=labels, zero_line=zero_line
            )
        if fig is not None:
            figs[gid] = fig
    return figs
