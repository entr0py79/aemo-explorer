#!/usr/bin/env python3
"""
AEMO NEM Price & Demand Explorer
DuckDB + Streamlit interactive dashboard
"""

import os
import math
import urllib.request
import duckdb
import streamlit as st
import plotly.graph_objects as go
import plotly.express as px
from plotly.subplots import make_subplots
import pandas as pd

# ── Config ────────────────────────────────────────────────────────────────────
_HERE    = os.path.dirname(os.path.abspath(__file__))
DB_PATH  = os.path.join(_HERE, "aemo.db")
CSV_DIR  = os.path.join(_HERE, "CSVs")
DB_URL   = "https://github.com/entr0py79/aemo-explorer/releases/download/v1.0/aemo.db"
REGIONS = ["NSW1", "QLD1", "VIC1", "TAS1"]
REGION_COLOURS = {
    "NSW1": "#1f77b4",
    "QLD1": "#d62728",
    "VIC1": "#2ca02c",
    "TAS1": "#9467bd",
}

st.set_page_config(
    page_title="AEMO NEM Explorer",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Auto-download database on first run ───────────────────────────────────────
if not os.path.exists(DB_PATH):
    with st.spinner("Downloading database (75 MB, first run only — please wait)…"):
        urllib.request.urlretrieve(DB_URL, DB_PATH)
    st.rerun()

# ── Database setup ─────────────────────────────────────────────────────────────
@st.cache_resource
def get_db():
    """Connect to (or build) the DuckDB database."""
    con = duckdb.connect(DB_PATH)
    con.execute("""
        CREATE TABLE IF NOT EXISTS nem (
            region      VARCHAR,
            ts          TIMESTAMP,
            total_demand DOUBLE,
            rrp          DOUBLE
        )
    """)
    existing = con.execute("SELECT COUNT(*) FROM nem").fetchone()[0]
    if existing == 0:
        with st.spinner("Building database from CSV files (first run only)…"):
            for region in REGIONS:
                csv_file = os.path.join(CSV_DIR, f"ALL_{region}.csv")
                if os.path.exists(csv_file):
                    con.execute(f"""
                        INSERT INTO nem
                        SELECT
                            REGION,
                            TRY_CAST(SETTLEMENTDATE AS TIMESTAMP),
                            TRY_CAST(TOTALDEMAND AS DOUBLE),
                            TRY_CAST(RRP AS DOUBLE)
                        FROM read_csv('{csv_file}',
                            strict_mode=false,
                            max_line_size=10000000
                        )
                        WHERE PERIODTYPE = 'TRADE'
                    """)
            con.execute("CREATE INDEX IF NOT EXISTS idx_ts ON nem(ts)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_region ON nem(region)")
    return con


con = get_db()

# ── Sidebar controls ───────────────────────────────────────────────────────────
st.sidebar.title("⚡ NEM Explorer")
st.sidebar.markdown("---")

date_min = con.execute("SELECT MIN(ts)::DATE FROM nem").fetchone()[0]
date_max = con.execute("SELECT MAX(ts)::DATE FROM nem").fetchone()[0]

selected_regions = st.sidebar.multiselect(
    "Regions", REGIONS, default=["NSW1", "VIC1"]
)

col1, col2 = st.sidebar.columns(2)
start_date = col1.date_input("From", value=pd.Timestamp("2023-01-01"), min_value=date_min, max_value=date_max)
end_date   = col2.date_input("To",   value=date_max, min_value=date_min, max_value=date_max)

resample = st.sidebar.selectbox(
    "Aggregation",
    ["30 min (raw)", "Hourly", "Daily", "Weekly", "Monthly"],
    index=2,
)

st.sidebar.markdown("---")
st.sidebar.markdown("**Year-over-year comparison**")
yoy_metric = st.sidebar.radio("Metric", ["RRP (c/kWh)", "Demand (MW)"], horizontal=True)
yoy_years  = st.sidebar.multiselect(
    "Years to compare",
    list(range(2020, date_max.year + 1)),
    default=list(range(max(2020, date_max.year - 2), date_max.year + 1)),
)

# ── Helpers ────────────────────────────────────────────────────────────────────
TRUNC_MAP = {
    "30 min (raw)": "minute",  # no truncation needed
    "Hourly":  "hour",
    "Daily":   "day",
    "Weekly":  "week",
    "Monthly": "month",
}

def load_ts(regions: list[str], start, end, trunc: str) -> pd.DataFrame:
    if not regions:
        return pd.DataFrame()
    region_list = ", ".join(f"'{r}'" for r in regions)
    if trunc == "minute":
        sql = f"""
            SELECT region, ts, total_demand, rrp / 10.0 AS rrp
            FROM nem
            WHERE region IN ({region_list})
              AND ts >= '{start}' AND ts <= '{end}'
            ORDER BY ts
        """
    else:
        sql = f"""
            SELECT
                region,
                date_trunc('{trunc}', ts) AS ts,
                AVG(total_demand)         AS total_demand,
                AVG(rrp) / 10.0           AS rrp
            FROM nem
            WHERE region IN ({region_list})
              AND ts >= '{start}' AND ts <= '{end}'
            GROUP BY 1, 2
            ORDER BY 2
        """
    return con.execute(sql).df()


def load_yoy(regions: list[str], years: list[int], metric_col: str) -> pd.DataFrame:
    if not regions or not years:
        return pd.DataFrame()
    region_list = ", ".join(f"'{r}'" for r in regions)
    year_list   = ", ".join(str(y) for y in years)
    sql = f"""
        SELECT
            region,
            year(ts) AS year,
            dayofyear(ts) AS doy,
            AVG({metric_col}) / CASE WHEN '{metric_col}' = 'rrp' THEN 10.0 ELSE 1.0 END AS value
        FROM nem
        WHERE region IN ({region_list})
          AND year(ts) IN ({year_list})
        GROUP BY 1, 2, 3
        ORDER BY 2, 3
    """
    return con.execute(sql).df()


def load_stats(regions: list[str], start, end) -> pd.DataFrame:
    if not regions:
        return pd.DataFrame()
    region_list = ", ".join(f"'{r}'" for r in regions)
    sql = f"""
        SELECT
            region,
            ROUND(AVG(rrp) / 10.0, 3)      AS avg_rrp,
            ROUND(MIN(rrp) / 10.0, 3)      AS min_rrp,
            ROUND(MAX(rrp) / 10.0, 3)      AS max_rrp,
            ROUND(STDDEV(rrp) / 10.0, 3)   AS stddev_rrp,
            ROUND(AVG(total_demand), 0)     AS avg_demand,
            ROUND(MAX(total_demand), 0)     AS peak_demand,
            COUNT(*)                        AS intervals
        FROM nem
        WHERE region IN ({region_list})
          AND ts >= '{start}' AND ts <= '{end}'
        GROUP BY 1
        ORDER BY 1
    """
    return con.execute(sql).df()


# ── Main layout ────────────────────────────────────────────────────────────────
st.title("⚡ AEMO NEM — Price & Demand Explorer")
st.caption(f"Data: {date_min} → {date_max} | Regions: NSW1, QLD1, VIC1, TAS1")

if not selected_regions:
    st.warning("Select at least one region in the sidebar.")
    st.stop()

trunc = TRUNC_MAP[resample]
df = load_ts(selected_regions, start_date, end_date, trunc)

if df.empty:
    st.warning("No data for the selected filters.")
    st.stop()

stats = load_stats(selected_regions, start_date, end_date)

# ── Metric summary cards (always visible) ─────────────────────────────────────
cols = st.columns(len(selected_regions))
for i, region in enumerate(selected_regions):
    row = stats[stats.region == region]
    if row.empty:
        continue
    row = row.iloc[0]
    cols[i].metric(f"{region} — Avg RRP", f"{row.avg_rrp}c/kWh")
    cols[i].metric("Peak Demand", f"{int(row.peak_demand):,} MW")

st.markdown("---")

# ── Top-level navigation tabs ─────────────────────────────────────────────────
(tab_price, tab_demand, tab_yoy, tab_heatmap,
 tab_stats, tab_dist, tab_neg, tab_arb) = st.tabs([
    "Spot Price",
    "Total Demand",
    "Year on Year",
    "RRP Heatmap",
    "Summary Stats",
    "Price Distribution",
    "Negative Prices",
    "Arbitrage",
])

# ── Spot Price ────────────────────────────────────────────────────────────────
with tab_price:
    fig_price = go.Figure()
    for region in selected_regions:
        d = df[df.region == region]
        fig_price.add_trace(go.Scatter(
            x=d.ts, y=d.rrp,
            name=region,
            mode="lines",
            line=dict(color=REGION_COLOURS.get(region), width=1),
        ))
    fig_price.update_layout(
        title="Spot Price (RRP c/kWh)",
        xaxis=dict(rangeslider=dict(visible=True), type="date"),
        yaxis_title="c/kWh",
        hovermode="x unified",
        height=500,
        margin=dict(t=40, b=20),
    )
    st.plotly_chart(fig_price, use_container_width=True)

# ── Total Demand ──────────────────────────────────────────────────────────────
with tab_demand:
    fig_demand = go.Figure()
    for region in selected_regions:
        d = df[df.region == region]
        fig_demand.add_trace(go.Scatter(
            x=d.ts, y=d.total_demand,
            name=region,
            mode="lines",
            line=dict(color=REGION_COLOURS.get(region), width=1),
        ))
    fig_demand.update_layout(
        title="Total Demand (MW)",
        xaxis=dict(rangeslider=dict(visible=True), type="date"),
        yaxis_title="MW",
        hovermode="x unified",
        height=500,
        margin=dict(t=40, b=20),
    )
    st.plotly_chart(fig_demand, use_container_width=True)

# ── Year on Year ──────────────────────────────────────────────────────────────
with tab_yoy:
    metric_col   = "rrp" if yoy_metric == "RRP (c/kWh)" else "total_demand"
    metric_label = "c/kWh" if metric_col == "rrp" else "MW"
    df_yoy = load_yoy(selected_regions, yoy_years, metric_col)
    if not df_yoy.empty:
        region_tabs = st.tabs(selected_regions)
        for rtab, region in zip(region_tabs, selected_regions):
            with rtab:
                d = df_yoy[df_yoy.region == region]
                fig_yoy = go.Figure()
                for year in sorted(d.year.unique()):
                    dy = d[d.year == year].sort_values("doy")
                    fig_yoy.add_trace(go.Scatter(
                        x=dy.doy, y=dy.value,
                        name=str(year),
                        mode="lines",
                        line=dict(width=1.5),
                    ))
                fig_yoy.update_layout(
                    title=f"{region} — {yoy_metric} by day of year",
                    xaxis_title="Day of year",
                    yaxis_title=metric_label,
                    hovermode="x unified",
                    height=480,
                    margin=dict(t=40, b=20),
                )
                st.plotly_chart(fig_yoy, use_container_width=True)

# ── RRP Heatmap ───────────────────────────────────────────────────────────────
with tab_heatmap:
    heatmap_region = st.selectbox("Region", selected_regions, key="heatmap_region")
    sql_heat = f"""
        SELECT
            year(ts)  AS year,
            month(ts) AS month,
            AVG(rrp) / 10.0  AS avg_rrp
        FROM nem
        WHERE region = '{heatmap_region}'
          AND ts >= '{date_min}' AND ts <= '{date_max}'
        GROUP BY 1, 2
        ORDER BY 1, 2
    """
    df_heat = con.execute(sql_heat).df()
    if not df_heat.empty:
        pivot = df_heat.pivot(index="year", columns="month", values="avg_rrp").round(2)
        pivot.columns = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]
        fig_heat = px.imshow(
            pivot,
            text_auto=".2f",
            color_continuous_scale="RdYlGn_r",
            labels=dict(color="c/kWh"),
            aspect="auto",
        )
        fig_heat.update_layout(height=400, margin=dict(t=20, b=20))
        st.plotly_chart(fig_heat, use_container_width=True)
        st.caption("Monthly average RRP (c/kWh) across all available data. Darker red = higher prices.")

# ── Summary Stats ─────────────────────────────────────────────────────────────
with tab_stats:
    stats_display = stats.rename(columns={
        "region":      "Region",
        "avg_rrp":     "Avg RRP (c/kWh)",
        "min_rrp":     "Min RRP (c/kWh)",
        "max_rrp":     "Max RRP (c/kWh)",
        "stddev_rrp":  "Std Dev (c/kWh)",
        "avg_demand":  "Avg Demand (MW)",
        "peak_demand": "Peak Demand (MW)",
        "intervals":   "Intervals",
    })
    st.dataframe(stats_display, use_container_width=True, hide_index=True)
    st.caption(f"Period: {start_date} → {end_date}")

# ── Price Distribution ────────────────────────────────────────────────────────
with tab_dist:
    st.caption("Negative spot price: consumers are effectively paid to consume; solar exporters pay to feed in.")
    bucket_region = st.selectbox("Region", selected_regions, key="bucket_region")

    def load_buckets(region: str, start, end) -> pd.DataFrame:
        sql = f"""
            WITH classified AS (
                SELECT
                    CASE
                        WHEN rrp < 0      THEN '1. Negative  (< 0 c/kWh)'
                        WHEN rrp < 110    THEN '2. 0 – 11 c/kWh'
                        WHEN rrp < 200    THEN '3. 11.1 – 19.9 c/kWh'
                        WHEN rrp < 300    THEN '4. 20 – 30 c/kWh'
                        WHEN rrp < 1000   THEN '5. 30c – $1.00/kWh'
                        WHEN rrp < 5000   THEN '6. $1.00 – $5.00/kWh'
                        WHEN rrp < 10000  THEN '7. $5.00 – $10.00/kWh'
                        ELSE                   '8. Above $10.00/kWh'
                    END AS bucket
                FROM nem
                WHERE region = '{region}'
                  AND ts >= '{start}' AND ts <= '{end}'
            ),
            total AS (SELECT COUNT(*) AS n FROM classified)
            SELECT
                bucket                                          AS "Price bucket",
                COUNT(*)                                        AS "5-min intervals",
                ROUND(100.0 * COUNT(*) / MAX(total.n), 3)      AS "% of total"
            FROM classified, total
            GROUP BY bucket
            ORDER BY bucket
        """
        return con.execute(sql).df()

    df_buckets = load_buckets(bucket_region, start_date, end_date)
    if not df_buckets.empty:
        total_ivs = int(df_buckets["5-min intervals"].sum())
        st.dataframe(
            df_buckets.style.format({"5-min intervals": "{:,}", "% of total": "{:.3f}%"}),
            use_container_width=True,
            hide_index=True,
        )
        st.caption(f"Total intervals: {total_ivs:,}  |  {bucket_region}  |  {start_date} → {end_date}")
        fig_buckets = px.bar(
            df_buckets,
            x="Price bucket",
            y="% of total",
            text="% of total",
            color="% of total",
            color_continuous_scale="RdYlGn_r",
            labels={"% of total": "% of 5-min intervals"},
        )
        fig_buckets.update_traces(texttemplate="%{text:.3f}%", textposition="outside")
        fig_buckets.update_layout(
            height=460,
            margin=dict(t=20, b=100),
            coloraxis_showscale=False,
            xaxis_tickangle=-25,
        )
        st.plotly_chart(fig_buckets, use_container_width=True)

# ── Negative Prices ───────────────────────────────────────────────────────────
with tab_neg:
    st.caption(
        "When the spot price goes negative, wholesale feed-in customers (e.g. Amber) pay to export. "
        "Bars show how many 5-minute intervals per month had a negative RRP, and the % of that month."
    )

    def load_negative_by_month(region: str, start, end) -> pd.DataFrame:
        sql = f"""
            SELECT
                date_trunc('month', ts)                                          AS month,
                COUNT(*) FILTER (WHERE rrp < 0)                                  AS neg_intervals,
                COUNT(*)                                                          AS total_intervals,
                ROUND(100.0 * COUNT(*) FILTER (WHERE rrp < 0) / COUNT(*), 2)    AS pct_negative
            FROM nem
            WHERE region = '{region}'
              AND ts >= '{start}' AND ts <= '{end}'
            GROUP BY 1
            ORDER BY 1
        """
        return con.execute(sql).df()

    neg_region_tabs = st.tabs(selected_regions)
    for ntab, region in zip(neg_region_tabs, selected_regions):
        with ntab:
            df_neg = load_negative_by_month(region, start_date, end_date)
            if df_neg.empty or df_neg.neg_intervals.sum() == 0:
                st.info("No negative price intervals in this period.")
                continue
            fig_neg = go.Figure()
            fig_neg.add_bar(
                x=df_neg.month,
                y=df_neg.neg_intervals,
                name="Negative intervals",
                marker_color="#d62728",
                text=df_neg.pct_negative.apply(lambda v: f"{v:.2f}%"),
                textposition="outside",
                hovertemplate="%{x|%b %Y}<br>%{y:,} intervals (%{text})<extra></extra>",
            )
            fig_neg.update_layout(
                yaxis_title="5-min intervals with RRP < 0",
                xaxis_title=None,
                height=420,
                margin=dict(t=20, b=20),
            )
            st.plotly_chart(fig_neg, use_container_width=True)
            total_neg = int(df_neg.neg_intervals.sum())
            total_all = int(df_neg.total_intervals.sum())
            st.caption(
                f"{region}: {total_neg:,} negative intervals out of {total_all:,} total "
                f"({100*total_neg/total_all:.3f}%) — {start_date} → {end_date}"
            )

# ── Arbitrage ─────────────────────────────────────────────────────────────────
with tab_arb:
    st.caption(
        "Solar window: 10:00–14:00 (peak generation, prices suppressed). "
        "Evening peak: 17:00–20:00 (solar gone, demand peaks). "
        "Spread = evening avg − solar avg. A larger spread = more battery arbitrage value."
    )
    arb_region = st.selectbox("Region", selected_regions, key="arb_region")

    def load_hourly_profile(region: str, start, end) -> pd.DataFrame:
        sql = f"""
            SELECT
                hour(ts)            AS hour,
                AVG(rrp) / 10.0     AS avg_price,
                PERCENTILE_CONT(0.1) WITHIN GROUP (ORDER BY rrp / 10.0) AS p10,
                PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY rrp / 10.0) AS p90
            FROM nem
            WHERE region = '{region}'
              AND ts >= '{start}' AND ts <= '{end}'
            GROUP BY 1
            ORDER BY 1
        """
        return con.execute(sql).df()

    def load_arbitrage_spread(region: str, start, end) -> pd.DataFrame:
        sql = f"""
            SELECT
                date_trunc('month', ts)                                                   AS month,
                AVG(CASE WHEN hour(ts) BETWEEN 10 AND 13 THEN rrp / 10.0 END)            AS solar_avg,
                AVG(CASE WHEN hour(ts) BETWEEN 17 AND 19 THEN rrp / 10.0 END)            AS evening_avg,
                AVG(CASE WHEN hour(ts) BETWEEN 17 AND 19 THEN rrp / 10.0 END)
                  - AVG(CASE WHEN hour(ts) BETWEEN 10 AND 13 THEN rrp / 10.0 END)        AS spread
            FROM nem
            WHERE region = '{region}'
              AND ts >= '{start}' AND ts <= '{end}'
            GROUP BY 1
            ORDER BY 1
        """
        return con.execute(sql).df()

    col_profile, col_spread = st.columns(2)

    with col_profile:
        st.markdown("**Average daily price profile (duck curve)**")
        df_profile = load_hourly_profile(arb_region, start_date, end_date)
        if not df_profile.empty:
            fig_duck = go.Figure()
            fig_duck.add_trace(go.Scatter(
                x=df_profile.hour, y=df_profile.p90,
                mode="lines", line=dict(width=0),
                showlegend=False, hoverinfo="skip",
            ))
            fig_duck.add_trace(go.Scatter(
                x=df_profile.hour, y=df_profile.p10,
                fill="tonexty",
                fillcolor="rgba(100,149,237,0.15)",
                mode="lines", line=dict(width=0),
                name="P10–P90 band", hoverinfo="skip",
            ))
            fig_duck.add_trace(go.Scatter(
                x=df_profile.hour, y=df_profile.avg_price,
                mode="lines+markers",
                line=dict(color=REGION_COLOURS.get(arb_region), width=2),
                name="Avg price",
                hovertemplate="Hour %{x}:00 — %{y:.2f} c/kWh<extra></extra>",
            ))
            fig_duck.add_vrect(x0=10, x1=14, fillcolor="gold",      opacity=0.12, line_width=0, annotation_text="Solar", annotation_position="top left")
            fig_duck.add_vrect(x0=17, x1=20, fillcolor="orangered", opacity=0.12, line_width=0, annotation_text="Evening peak", annotation_position="top left")
            fig_duck.update_layout(
                yaxis_title="c/kWh",
                xaxis=dict(title="Hour of day", tickvals=list(range(0, 24, 3))),
                height=400,
                margin=dict(t=20, b=20),
                legend=dict(orientation="h", y=-0.2),
            )
            st.plotly_chart(fig_duck, use_container_width=True)

    with col_spread:
        st.markdown("**Monthly arbitrage spread (evening − solar)**")
        df_arb = load_arbitrage_spread(arb_region, start_date, end_date)
        if not df_arb.empty:
            fig_arb = go.Figure()
            fig_arb.add_bar(
                x=df_arb.month,
                y=df_arb.solar_avg,
                name="Solar window avg",
                marker_color="gold",
                hovertemplate="%{x|%b %Y}<br>Solar avg: %{y:.2f} c/kWh<extra></extra>",
            )
            fig_arb.add_bar(
                x=df_arb.month,
                y=df_arb.evening_avg,
                name="Evening peak avg",
                marker_color="orangered",
                hovertemplate="%{x|%b %Y}<br>Evening avg: %{y:.2f} c/kWh<extra></extra>",
            )
            fig_arb.add_trace(go.Scatter(
                x=df_arb.month,
                y=df_arb.spread,
                name="Spread",
                mode="lines+markers",
                line=dict(color="white", width=2, dash="dot"),
                hovertemplate="%{x|%b %Y}<br>Spread: %{y:.2f} c/kWh<extra></extra>",
            ))
            fig_arb.update_layout(
                barmode="group",
                yaxis_title="c/kWh",
                xaxis_title=None,
                height=400,
                margin=dict(t=20, b=20),
                legend=dict(orientation="h", y=-0.2),
            )
            st.plotly_chart(fig_arb, use_container_width=True)

    # ── Arbitrage Calculator ───────────────────────────────────────────────────
    st.markdown("---")
    st.subheader("Arbitrage Calculator")
    st.caption(
        "Ideal conditions: perfect foresight, one full charge/discharge cycle per day, "
        "no round-trip efficiency losses. Results are an upper-bound estimate. "
        "Prices used are wholesale RRP — actual retailer spreads will differ."
    )

    cc1, cc2, cc3 = st.columns(3)
    with cc1:
        grid_type = st.selectbox(
            "Grid Connection",
            ["Single Phase — 10 kW feed-in", "Three Phase — 30 kW feed-in"],
            key="calc_grid",
        )
    with cc2:
        inverter_kw = st.selectbox(
            "Inverter Size (kW)",
            [2.5, 5.0, 6.0, 8.0, 10.0, 12.0, 15.0, 20.0, 25.0, 30.0],
            index=4,
            key="calc_inverter",
        )
    with cc3:
        battery_kwh = st.selectbox(
            "Battery Size (kWh)",
            [10.0, 13.5, 15.0, 20.0, 24.0, 30.0, 32.0],
            index=1,
            key="calc_battery",
        )

    calc_region = st.selectbox("Region", selected_regions, key="calc_region")

    grid_limit        = 10.0 if "Single" in grid_type else 30.0
    effective_power   = min(inverter_kw, grid_limit)          # kW
    energy_per_iv     = effective_power * (5.0 / 60.0)        # kWh per 5-min slot
    n_slots           = math.ceil(battery_kwh / energy_per_iv) # slots to fill/empty battery
    charge_minutes    = n_slots * 5

    # Derived info row
    di1, di2, di3, di4 = st.columns(4)
    di1.metric("Effective Export Power", f"{effective_power:.1f} kW")
    di2.metric("Energy per 5-min slot",  f"{energy_per_iv:.2f} kWh")
    di3.metric("Slots to charge/discharge", str(n_slots))
    di4.metric("Charge / discharge time", f"{charge_minutes} min")

    def load_calc(region: str, start, end, n: int, e: float) -> pd.DataFrame:
        sql = f"""
            WITH ranked AS (
                SELECT
                    ts::DATE AS day,
                    rrp,
                    ROW_NUMBER() OVER (PARTITION BY ts::DATE ORDER BY rrp ASC)  AS rn_asc,
                    ROW_NUMBER() OVER (PARTITION BY ts::DATE ORDER BY rrp DESC) AS rn_desc
                FROM nem
                WHERE region = '{region}'
                  AND ts >= '{start}' AND ts <= '{end}'
            ),
            daily AS (
                SELECT
                    day,
                    SUM(CASE WHEN rn_asc  <= {n}
                             THEN rrp * {e} / 1000.0 ELSE 0 END)               AS charge_cost,
                    SUM(CASE WHEN rn_desc <= {n} AND rn_asc > {n}
                             THEN rrp * {e} / 1000.0 ELSE 0 END)               AS discharge_rev
                FROM ranked
                GROUP BY day
            )
            SELECT
                day,
                ROUND(charge_cost,    4)                              AS charge_cost,
                ROUND(discharge_rev,  4)                              AS discharge_rev,
                ROUND(GREATEST(discharge_rev - charge_cost, 0), 4)   AS daily_profit,
                date_trunc('month', day::TIMESTAMP)                   AS month
            FROM daily
            ORDER BY day
        """
        return con.execute(sql).df()

    with st.spinner("Calculating…"):
        df_calc = load_calc(calc_region, start_date, end_date, n_slots, energy_per_iv)

    if not df_calc.empty:
        total_profit    = df_calc.daily_profit.sum()
        avg_daily       = df_calc.daily_profit.mean()
        best_day_val    = df_calc.daily_profit.max()
        best_day_date   = df_calc.loc[df_calc.daily_profit.idxmax(), "day"]
        profitable_days = (df_calc.daily_profit > 0).sum()
        total_days      = len(df_calc)

        # Summary metrics
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Total Profit",        f"${total_profit:,.2f}")
        m2.metric("Avg Daily Profit",    f"${avg_daily:.2f}")
        m3.metric("Best Single Day",     f"${best_day_val:.2f}", str(best_day_date))
        m4.metric("Profitable Days",     f"{profitable_days:,} / {total_days:,}")
        m5.metric("Hit Rate",            f"{100*profitable_days/total_days:.1f}%")

        # Monthly profit bar + cumulative line
        df_monthly = (
            df_calc.groupby("month")["daily_profit"]
            .sum()
            .reset_index()
            .rename(columns={"daily_profit": "monthly_profit"})
        )
        df_monthly["cumulative"] = df_monthly.monthly_profit.cumsum()

        fig_calc = go.Figure()
        fig_calc.add_bar(
            x=df_monthly.month,
            y=df_monthly.monthly_profit,
            name="Monthly profit",
            marker_color="mediumseagreen",
            hovertemplate="%{x|%b %Y}<br>$%{y:,.2f}<extra></extra>",
        )
        fig_calc.add_trace(go.Scatter(
            x=df_monthly.month,
            y=df_monthly.cumulative,
            name="Cumulative profit",
            mode="lines+markers",
            yaxis="y2",
            line=dict(color="gold", width=2),
            hovertemplate="%{x|%b %Y}<br>Cumulative: $%{y:,.2f}<extra></extra>",
        ))
        fig_calc.update_layout(
            yaxis=dict(title="Monthly profit ($)", side="left"),
            yaxis2=dict(title="Cumulative profit ($)", side="right", overlaying="y"),
            xaxis_title=None,
            hovermode="x unified",
            height=420,
            margin=dict(t=20, b=20),
            legend=dict(orientation="h", y=-0.15),
        )
        st.plotly_chart(fig_calc, use_container_width=True)

        # Daily detail (expandable)
        with st.expander("Daily breakdown"):
            st.dataframe(
                df_calc[["day", "charge_cost", "discharge_rev", "daily_profit"]]
                .rename(columns={
                    "day":           "Date",
                    "charge_cost":   "Charge Cost ($)",
                    "discharge_rev": "Discharge Revenue ($)",
                    "daily_profit":  "Profit ($)",
                })
                .style.format({
                    "Charge Cost ($)":         "${:.2f}",
                    "Discharge Revenue ($)":   "${:.2f}",
                    "Profit ($)":              "${:.2f}",
                }),
                use_container_width=True,
                hide_index=True,
            )
