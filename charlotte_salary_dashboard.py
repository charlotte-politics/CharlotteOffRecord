"""
Charlotte, NC — City Employee Salary Trend & Anomaly Dashboard
==============================================================
Source: City of Charlotte Open Data Portal
  Page:  https://data.charlottenc.gov/datasets/city-of-charlotte-employee-salaries/explore
  CSV:   https://data.charlottenc.gov/api/download/v1/items/2eaeb9bbc40c4bc6816170ba08e71021/csv?layers=1
  REST:  https://gis.charlottenc.gov/arcgis/rest/services/ODP/CityofCharlotteEmployeeSalaries/MapServer/1

Data is appended quarterly; each row = one employee in one (Year, Quarter).
Fields: Name, Unit, Dept, Job_Title, Annual_Rt, Hourly_Rate,
        Full_or_Part_Time, Regular_or_Temp, Year, Quarter

Run:
    pip install pandas numpy plotly requests
    python charlotte_salary_dashboard.py                # fetch (cached) + build dashboard
    python charlotte_salary_dashboard.py --refresh      # force re-download
    python charlotte_salary_dashboard.py --csv my.csv   # use a local export

Output: charlotte_salary_dashboard.html  (self-contained, opens in any browser)
Also writes: charlotte_salary_anomalies.csv (every flagged row, for your own digging)
"""

import argparse
import io
import os
import sys
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

CSV_URL = ("https://data.charlottenc.gov/api/download/v1/items/"
           "2eaeb9bbc40c4bc6816170ba08e71021/csv?layers=1")
CACHE = "charlotte_salaries_raw.csv"
OUT_HTML = "charlotte_salary_dashboard.html"
OUT_FLAGS = "charlotte_salary_anomalies.csv"

# ---- tuning knobs (change these to make the dashboard more/less sensitive) ----
RAISE_ABS = 10_000        # a "big" raise in dollars
RAISE_PCT = 0.15          # a "big" raise in percent
MASSIVE_PCT = 0.30        # "massive" raise in percent
MASSIVE_ABS = 25_000      # "massive" raise in dollars
Z_OUTLIER = 3.0           # robust z-score cutoff for salary outliers
MIN_OBS = 4               # min quarters before an employee counts as a trend
MIN_PEERS = 5             # min peers in a job title for peer comparison


# ============================== LOAD ==============================
def load_data(csv_path=None, refresh=False):
    if csv_path:
        df = pd.read_csv(csv_path, low_memory=False)
        print(f"Loaded local file: {csv_path} ({len(df):,} rows)")
    else:
        if refresh or not os.path.exists(CACHE):
            import requests
            print("Downloading from data.charlottenc.gov ...")
            r = requests.get(CSV_URL, timeout=180)
            r.raise_for_status()
            with open(CACHE, "wb") as f:
                f.write(r.content)
            print(f"Saved {CACHE} ({len(r.content)/1e6:.1f} MB)")
        df = pd.read_csv(CACHE, low_memory=False)
        print(f"Loaded {CACHE} ({len(df):,} rows)")
    return df


def clean(df):
    df.columns = [c.strip() for c in df.columns]
    ren = {}
    for c in df.columns:
        k = c.lower().replace(" ", "_").replace("-", "_")
        ren[c] = {
            "name": "Name", "unit": "Unit", "dept": "Dept",
            "department": "Dept", "job_title": "Job_Title",
            "annual_rt": "Annual_Rt", "annual_rate": "Annual_Rt",
            "hourly_rate": "Hourly_Rate", "hourly_rt": "Hourly_Rate",
            "full_or_part_time": "Full_or_Part_Time",
            "regular_or_temp": "Regular_or_Temp",
            "year": "Year", "quarter": "Quarter",
        }.get(k, c)
    df = df.rename(columns=ren)

    for c in ["Name", "Unit", "Dept", "Job_Title", "Full_or_Part_Time", "Regular_or_Temp"]:
        if c in df.columns:
            df[c] = df[c].astype(str).str.strip()
    df["Name"] = df["Name"].str.replace(r"\s+", " ", regex=True)
    df["Job_Title"] = df["Job_Title"].str.replace(r"\s+", " ", regex=True)

    df["Annual_Rt"] = pd.to_numeric(df["Annual_Rt"], errors="coerce")
    df["Year"] = pd.to_numeric(df["Year"], errors="coerce").astype("Int64")
    df["Quarter"] = pd.to_numeric(df["Quarter"], errors="coerce").astype("Int64")
    df = df.dropna(subset=["Name", "Year", "Quarter", "Annual_Rt"])
    df = df[df["Annual_Rt"] > 0]

    df["Year"] = df["Year"].astype(int)
    df["Quarter"] = df["Quarter"].astype(int)
    df["Period"] = df["Year"].astype(str) + "Q" + df["Quarter"].astype(str)
    df["PeriodNum"] = df["Year"] * 4 + df["Quarter"]
    df["PeriodDate"] = pd.PeriodIndex(
        df["Year"].astype(str) + "Q" + df["Quarter"].astype(str), freq="Q"
    ).to_timestamp(how="end")
    df["Key"] = df["Name"].str.upper() + "|" + df["Unit"].str.upper()
    df = df.sort_values(["Key", "PeriodNum"])
    return df


# ============================== ANALYTICS ==============================
def robust_z(s):
    med = s.median()
    mad = (s - med).abs().median()
    if not mad or np.isnan(mad):
        return pd.Series(0.0, index=s.index)
    return 0.6745 * (s - med) / mad


def employee_trends(df):
    """Per-employee raise history, tenure, volatility, direction."""
    rows = []
    for key, sub in df.groupby("Key"):
        sub = sub.drop_duplicates("PeriodNum").sort_values("PeriodNum")
        if len(sub) < 2:
            continue
        pay = sub["Annual_Rt"].to_numpy()
        per = sub["PeriodNum"].to_numpy()
        d = np.diff(pay)
        pct = np.where(pay[:-1] > 0, d / pay[:-1], np.nan)
        gaps = np.diff(per)
        i_max = int(np.nanargmax(np.abs(d)))
        rows.append({
            "Key": key,
            "Name": sub["Name"].iloc[-1],
            "Unit": sub["Unit"].iloc[-1],
            "Dept": sub["Dept"].iloc[-1],
            "Job_Title": sub["Job_Title"].iloc[-1],
            "First_Period": sub["Period"].iloc[0],
            "Last_Period": sub["Period"].iloc[-1],
            "First_Pay": pay[0],
            "Last_Pay": pay[-1],
            "N_Obs": len(sub),
            "Total_Change": pay[-1] - pay[0],
            "Total_Pct": (pay[-1] - pay[0]) / pay[0] if pay[0] else np.nan,
            "Last_Change": d[-1],
            "Last_Pct": pct[-1] if len(pct) else np.nan,
            "Last_Change_Period": sub["Period"].iloc[-1],
            "Max_Jump_Abs": d[i_max],
            "Max_Jump_Pct": pct[i_max] if len(pct) else np.nan,
            "Max_Jump_Period": sub["Period"].iloc[i_max + 1],
            "Max_Jump_From": pay[i_max],
            "Max_Jump_To": pay[i_max + 1],
            "N_Raises": int((d > 0).sum()),
            "N_Cuts": int((d < 0).sum()),
            "N_Flat": int((d == 0).sum()),
            "Gap_Quarters": int((gaps > 1).sum()),
            "Tenure_Q": int(per[-1] - per[0] + 1),
            "CV": float(np.std(pay) / np.mean(pay)) if np.mean(pay) else np.nan,
        })
    t = pd.DataFrame(rows)
    if t.empty:
        return t
    t["Raise_Rate"] = t["N_Raises"] / (t["N_Obs"] - 1).clip(lower=1)
    return t


def peer_outliers(df):
    """Who is paid far from peers doing the same job title in the same unit."""
    latest = df.sort_values("PeriodNum").groupby("Key").tail(1).copy()
    out = []
    for (unit, title), sub in latest.groupby(["Unit", "Job_Title"]):
        if len(sub) < MIN_PEERS:
            continue
        z = robust_z(sub["Annual_Rt"])
        for i, r in sub.assign(_z=z).iterrows():
            if abs(r["_z"]) >= Z_OUTLIER:
                out.append({
                    "Name": r["Name"], "Unit": unit, "Dept": r["Dept"],
                    "Job_Title": title, "Period": r["Period"],
                    "Pay": r["Annual_Rt"],
                    "Peer_Median": sub["Annual_Rt"].median(),
                    "Peer_N": len(sub),
                    "Diff_From_Median": r["Annual_Rt"] - sub["Annual_Rt"].median(),
                    "Robust_Z": r["_z"],
                })
    return pd.DataFrame(out)


def dept_summary(df):
    """Department-level pay growth, headcount churn and raise culture."""
    latest_period = df["PeriodNum"].max()
    first_period = df["PeriodNum"].min()
    d = df.groupby(["Dept", "PeriodNum"]).agg(
        Headcount=("Key", "nunique"),
        Median_Pay=("Annual_Rt", "median"),
        Mean_Pay=("Annual_Rt", "mean"),
        Total_Payroll=("Annual_Rt", "sum"),
    ).reset_index()
    rows = []
    for dept, sub in d.groupby("Dept"):
        sub = sub.sort_values("PeriodNum")
        f = sub[sub["PeriodNum"] == first_period]
        l = sub[sub["PeriodNum"] == latest_period]
        if f.empty or l.empty:
            continue
        rows.append({
            "Dept": dept,
            "Headcount_First": int(f["Headcount"].iloc[0]),
            "Headcount_Last": int(l["Headcount"].iloc[0]),
            "Headcount_Change": int(l["Headcount"].iloc[0] - f["Headcount"].iloc[0]),
            "Median_First": float(f["Median_Pay"].iloc[0]),
            "Median_Last": float(l["Median_Pay"].iloc[0]),
            "Median_Pct": float((l["Median_Pay"].iloc[0] - f["Median_Pay"].iloc[0])
                                / f["Median_Pay"].iloc[0]) if f["Median_Pay"].iloc[0] else np.nan,
            "Payroll_First": float(f["Total_Payroll"].iloc[0]),
            "Payroll_Last": float(l["Total_Payroll"].iloc[0]),
        })
    return pd.DataFrame(rows)


def build_flags(df, trends, peers):
    """One tidy table of every anomaly the dashboard surfaces."""
    f = []
    if not trends.empty:
        big = trends[(trends["Max_Jump_Pct"] >= RAISE_PCT) & (trends["Max_Jump_Abs"] >= RAISE_ABS)]
        for _, r in big.iterrows():
            f.append({"Flag": "Big raise", "Name": r["Name"], "Dept": r["Dept"],
                      "Job_Title": r["Job_Title"], "Period": r["Max_Jump_Period"],
                      "Detail": f"+${r['Max_Jump_Abs']:,.0f} ({r['Max_Jump_Pct']*100:.1f}%) "
                                f"${r['Max_Jump_From']:,.0f} -> ${r['Max_Jump_To']:,.0f}",
                      "Value": r["Max_Jump_Abs"]})
        mas = trends[(trends["Max_Jump_Pct"] >= MASSIVE_PCT) | (trends["Max_Jump_Abs"] >= MASSIVE_ABS)]
        for _, r in mas.iterrows():
            f.append({"Flag": "MASSIVE raise", "Name": r["Name"], "Dept": r["Dept"],
                      "Job_Title": r["Job_Title"], "Period": r["Max_Jump_Period"],
                      "Detail": f"+${r['Max_Jump_Abs']:,.0f} ({r['Max_Jump_Pct']*100:.1f}%) "
                                f"${r['Max_Jump_From']:,.0f} -> ${r['Max_Jump_To']:,.0f}",
                      "Value": r["Max_Jump_Abs"]})
        cuts = trends[trends["Max_Jump_Pct"] <= -RAISE_PCT]
        for _, r in cuts.iterrows():
            f.append({"Flag": "Pay cut", "Name": r["Name"], "Dept": r["Dept"],
                      "Job_Title": r["Job_Title"], "Period": r["Max_Jump_Period"],
                      "Detail": f"${r['Max_Jump_Abs']:,.0f} ({r['Max_Jump_Pct']*100:.1f}%)",
                      "Value": r["Max_Jump_Abs"]})
        frozen = trends[(trends["N_Obs"] >= MIN_OBS) & (trends["N_Raises"] == 0)]
        for _, r in frozen.iterrows():
            f.append({"Flag": "Never raised", "Name": r["Name"], "Dept": r["Dept"],
                      "Job_Title": r["Job_Title"], "Period": r["Last_Period"],
                      "Detail": f"flat/cut across {r['N_Obs']} quarters at ${r['Last_Pay']:,.0f}",
                      "Value": 0})
        volatile = trends[(trends["N_Obs"] >= MIN_OBS) & (trends["CV"] >= 0.15)]
        for _, r in volatile.iterrows():
            f.append({"Flag": "Volatile pay", "Name": r["Name"], "Dept": r["Dept"],
                      "Job_Title": r["Job_Title"], "Period": r["Last_Period"],
                      "Detail": f"CV {r['CV']*100:.0f}%, {r['N_Raises']} raises / {r['N_Cuts']} cuts",
                      "Value": r["CV"]})
    if not peers.empty:
        for _, r in peers.iterrows():
            f.append({"Flag": "Peer outlier", "Name": r["Name"], "Dept": r["Dept"],
                      "Job_Title": r["Job_Title"], "Period": r["Period"],
                      "Detail": f"${r['Pay']:,.0f} vs peer median ${r['Peer_Median']:,.0f} "
                                f"(z={r['Robust_Z']:+.1f}, n={r['Peer_N']})",
                      "Value": r["Diff_From_Median"]})
    return pd.DataFrame(f)


# ============================== DASHBOARD ==============================
CSS = """
body{background:#0e1116;color:#e6edf3;font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;margin:0;padding:0}
.wrap{max-width:1500px;margin:0 auto;padding:24px 28px 80px}
h1{font-size:26px;margin:0 0 4px}
.sub{color:#8b949e;font-size:13px;margin-bottom:22px}
h2{font-size:18px;margin:38px 0 6px;border-left:4px solid #2f81f7;padding-left:10px}
.note{color:#8b949e;font-size:12.5px;margin:0 0 12px;line-height:1.5}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:18px 0 6px}
.kpi{background:#161b22;border:1px solid #21262d;border-radius:10px;padding:14px 16px}
.kpi .v{font-size:23px;font-weight:650;letter-spacing:-.5px}
.kpi .l{color:#8b949e;font-size:11.5px;text-transform:uppercase;letter-spacing:.6px;margin-top:4px}
.kpi .d{font-size:11.5px;margin-top:6px;color:#8b949e}
.up{color:#3fb950}.down{color:#f85149}.warn{color:#d29922}
.alert{background:#1c1410;border:1px solid #6b3f16;border-radius:10px;padding:14px 18px;margin:14px 0}
.alert h3{margin:0 0 8px;font-size:14px;color:#d29922;letter-spacing:.4px;text-transform:uppercase}
.alert ul{margin:0;padding-left:18px;line-height:1.65;font-size:13.5px}
.chart{background:#161b22;border:1px solid #21262d;border-radius:10px;margin:10px 0}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{position:sticky;top:0;background:#1c2128;text-align:left;padding:7px 9px;color:#8b949e;font-weight:600;border-bottom:1px solid #30363d}
td{padding:6px 9px;border-bottom:1px solid #21262d}
tr:hover td{background:#1c2128}
.scroll{max-height:520px;overflow:auto;border:1px solid #21262d;border-radius:10px;background:#161b22}
footer{color:#6e7681;font-size:11.5px;margin-top:40px;line-height:1.6}
"""


def chart(fig, height=420):
    return fig.to_html(full_html=False, include_plotlyjs=False,
                       config={"displayModeBar": False},
                       default_height=height, default_width="100%")


def table_html(t, max_rows=250, fmt=None):
    if t is None or t.empty:
        return "<p class='note'>No rows.</p>"
    t = t.head(max_rows).copy()
    if fmt:
        for c, f in fmt.items():
            if c in t.columns:
                t[c] = t[c].map(lambda v: f.format(v) if pd.notna(v) else "")
    return "<div class='scroll'><table>" + t.to_html(index=False, escape=False,
                                                     border=0) + "</table></div>"


def money(v):
    return f"${v:,.0f}" if pd.notna(v) else ""


def pct(v):
    return f"{v*100:+.1f}%" if pd.notna(v) else ""


def build_html(df, trends, peers, depts, flags):
    import plotly.express as px
    import plotly.graph_objects as go

    latest_p = df.loc[df["PeriodNum"].idxmax(), "Period"]
    first_p = df.loc[df["PeriodNum"].idxmin(), "Period"]
    latest = df.sort_values("PeriodNum").groupby("Key").tail(1)
    parts = []

    # ---------- header + KPIs ----------
    n_emp = latest["Key"].nunique()
    med = latest["Annual_Rt"].median()
    payroll = latest["Annual_Rt"].sum()
    n_massive = int((flags["Flag"] == "MASSIVE raise").sum()) if not flags.empty else 0
    n_big = int((flags["Flag"] == "Big raise").sum()) if not flags.empty else 0
    n_peer = int((flags["Flag"] == "Peer outlier").sum()) if not flags.empty else 0
    n_cut = int((flags["Flag"] == "Pay cut").sum()) if not flags.empty else 0

    parts.append(f"""<div class='wrap'>
<h1>City of Charlotte — Employee Salary Trend &amp; Anomaly Dashboard</h1>
<div class='sub'>Source: data.charlottenc.gov · {first_p} → {latest_p} · {len(df):,} records ·
{n_emp:,} unique employees in the latest quarter</div>
<div class='kpis'>
<div class='kpi'><div class='v'>{n_emp:,}</div><div class='l'>Employees (latest)</div><div class='d'>{latest_p}</div></div>
<div class='kpi'><div class='v'>{money(med)}</div><div class='l'>Median salary</div><div class='d'>latest quarter</div></div>
<div class='kpi'><div class='v'>${payroll/1e9:.2f}B</div><div class='l'>Total annual payroll</div><div class='d'>sum of annual rates</div></div>
<div class='kpi'><div class='v warn'>{n_massive}</div><div class='l'>Massive raises</div><div class='d'>&ge;{MASSIVE_PCT*100:.0f}% or &ge;${MASSIVE_ABS/1000:.0f}k in one quarter</div></div>
<div class='kpi'><div class='v'>{n_big}</div><div class='l'>Big raises</div><div class='d'>&ge;{RAISE_PCT*100:.0f}% and &ge;${RAISE_ABS/1000:.0f}k</div></div>
<div class='kpi'><div class='v'>{n_peer}</div><div class='l'>Peer outliers</div><div class='d'>paid far from same-title peers</div></div>
<div class='kpi'><div class='v down'>{n_cut}</div><div class='l'>Pay cuts</div><div class='d'>&ge;{RAISE_PCT*100:.0f}% drop</div></div>
</div>""")

    # ---------- headline findings ----------
    bullets = []
    if not trends.empty:
        top = trends.sort_values("Max_Jump_Abs", ascending=False).head(1)
        if not top.empty:
            r = top.iloc[0]
            bullets.append(f"Largest single-quarter jump: <b>{r['Name']}</b> ({r['Job_Title']}, {r['Dept']}) "
                           f"{money(r['Max_Jump_From'])} → {money(r['Max_Jump_To'])} in {r['Max_Jump_Period']}.")
        tp = trends[trends["N_Obs"] >= MIN_OBS].sort_values("Max_Jump_Pct", ascending=False).head(1)
        if not tp.empty:
            r = tp.iloc[0]
            bullets.append(f"Largest percentage jump: <b>{r['Name']}</b> ({r['Job_Title']}) "
                           f"{r['Max_Jump_Pct']*100:+.0f}% in {r['Max_Jump_Period']}.")
        fr = trends[(trends["N_Obs"] >= MIN_OBS) & (trends["N_Raises"] == 0)]
        if len(fr):
            bullets.append(f"<b>{len(fr):,}</b> employees with {MIN_OBS}+ quarters of history never got a raise "
                           f"(flat or cut the whole time).")
        vol = trends[(trends["N_Obs"] >= MIN_OBS) & (trends["CV"] >= 0.15)]
        if len(vol):
            bullets.append(f"<b>{len(vol):,}</b> employees show volatile pay (&ge;15% swing around their own average) — "
                           f"often temp/part-time or title changes.")
    if not depts.empty:
        d1 = depts.sort_values("Median_Pct", ascending=False).head(1)
        d2 = depts.sort_values("Median_Pct").head(1)
        if not d1.empty:
            bullets.append(f"Fastest median-pay growth: <b>{d1.iloc[0]['Dept']}</b> "
                           f"{d1.iloc[0]['Median_Pct']*100:+.1f}% ({first_p} → {latest_p}).")
        if not d2.empty:
            bullets.append(f"Slowest: <b>{d2.iloc[0]['Dept']}</b> {d2.iloc[0]['Median_Pct']*100:+.1f}%.")
    if not peers.empty:
        p1 = peers.reindex(peers["Robust_Z"].abs().sort_values(ascending=False).index).head(1)
        if not p1.empty:
            r = p1.iloc[0]
            bullets.append(f"Most extreme peer gap: <b>{r['Name']}</b> — {money(r['Pay'])} vs "
                           f"{money(r['Peer_Median'])} median for {r['Job_Title']} in {r['Unit']}.")
    if bullets:
        parts.append("<div class='alert'><h3>What stands out</h3><ul>" +
                     "".join(f"<li>{b}</li>" for b in bullets) + "</ul></div>")

    # ---------- 1. payroll + headcount over time ----------
    ts = df.groupby(["PeriodNum", "Period"]).agg(
        Payroll=("Annual_Rt", "sum"), Headcount=("Key", "nunique"),
        Median=("Annual_Rt", "median"), Mean=("Annual_Rt", "mean")).reset_index().sort_values("PeriodNum")
    fig = go.Figure()
    fig.add_bar(x=ts["Period"], y=ts["Payroll"] / 1e9, name="Total payroll ($B)",
                marker_color="#2f81f7", yaxis="y1")
    fig.add_scatter(x=ts["Period"], y=ts["Headcount"], name="Headcount",
                    mode="lines+markers", line=dict(color="#3fb950", width=2), yaxis="y2")
    fig.update_layout(template="plotly_dark", paper_bgcolor="#161b22", plot_bgcolor="#161b22",
                      title="Payroll and headcount by quarter",
                      yaxis=dict(title="Payroll ($B)"),
                      yaxis2=dict(title="Headcount", overlaying="y", side="right", showgrid=False),
                      legend=dict(orientation="h", y=1.12), margin=dict(l=60, r=60, t=70, b=40))
    parts.append("<h2>1 · Payroll &amp; headcount over time</h2>")
    parts.append("<p class='note'>Payroll is the sum of annual rates — it moves with both headcount and pay levels.</p>")
    parts.append("<div class='chart'>" + chart(fig, 380) + "</div>")

    # ---------- 2. distribution shift ----------
    fig = go.Figure()
    for p, col in [(first_p, "#8b949e"), (latest_p, "#2f81f7")]:
        sub = df[df["Period"] == p]["Annual_Rt"]
        if len(sub):
            fig.add_histogram(x=sub, name=p, opacity=0.65, marker_color=col, nbinsx=80)
    fig.update_layout(template="plotly_dark", paper_bgcolor="#161b22", plot_bgcolor="#161b22",
                      title=f"Salary distribution: {first_p} vs {latest_p}", barmode="overlay",
                      xaxis_title="Annual rate ($)", yaxis_title="Employees",
                      legend=dict(orientation="h", y=1.12), margin=dict(l=60, r=30, t=70, b=50))
    parts.append("<h2>2 · How the pay distribution moved</h2>")
    parts.append("<p class='note'>A right-shifted curve means the whole workforce got more expensive; a longer right tail means the top end pulled away.</p>")
    parts.append("<div class='chart'>" + chart(fig, 380) + "</div>")

    # ---------- 3. department growth ----------
    if not depts.empty:
        dd = depts.sort_values("Median_Pct", ascending=True).tail(20)
        fig = px.bar(dd, x="Median_Pct", y="Dept", orientation="h",
                     color="Median_Pct", color_continuous_scale="RdYlGn",
                     labels={"Median_Pct": "Median pay change", "Dept": ""},
                     title="Median pay growth by department (first → latest quarter)")
        fig.update_layout(template="plotly_dark", paper_bgcolor="#161b22", plot_bgcolor="#161b22",
                          coloraxis_showscale=False, margin=dict(l=10, r=30, t=60, b=40), height=560)
        fig.update_xaxes(tickformat=".0%")
        parts.append("<h2>3 · Department-level pay growth</h2>")
        parts.append("<p class='note'>Median change per department — robust to one director's raise skewing the average.</p>")
        parts.append("<div class='chart'>" + chart(fig, 560) + "</div>")

        dh = depts.sort_values("Headcount_Change")
        fig2 = go.Figure(go.Bar(x=dh["Headcount_Change"], y=dh["Dept"], orientation="h",
                                marker_color=["#f85149" if v < 0 else "#3fb950" for v in dh["Headcount_Change"]]))
        fig2.update_layout(template="plotly_dark", paper_bgcolor="#161b22", plot_bgcolor="#161b22",
                           title="Headcount change by department",
                           margin=dict(l=10, r=30, t=60, b=40), height=max(360, 18 * len(dh)))
        parts.append("<div class='chart'>" + chart(fig2, 420) + "</div>")

    # ---------- 4. biggest raises ----------
    parts.append("<h2>4 · Who got the biggest raises</h2>")
    parts.append(f"<p class='note'>Largest single-quarter increase per employee. Massive = &ge;{MASSIVE_PCT*100:.0f}% "
                 f"or &ge;${MASSIVE_ABS:,.0f}; big = &ge;{RAISE_PCT*100:.0f}% and &ge;${RAISE_ABS:,.0f}. "
                 f"A jump can be a real raise, a promotion, or a title/unit change — check the job title column.</p>")
    if not trends.empty:
        top = trends.sort_values("Max_Jump_Abs", ascending=False).head(25)[
            ["Name", "Dept", "Job_Title", "Max_Jump_Period", "Max_Jump_From", "Max_Jump_To",
             "Max_Jump_Abs", "Max_Jump_Pct"]]
        top.columns = ["Name", "Dept", "Job Title", "Quarter", "From", "To", "Increase", "%"]
        parts.append(table_html(top, 25, {"From": "${:,.0f}", "To": "${:,.0f}",
                                          "Increase": "${:,.0f}", "%": "{:+.1%}"}))

        fig = px.scatter(trends[trends["N_Obs"] >= 2], x="Max_Jump_Pct", y="Max_Jump_Abs",
                         size="Last_Pay", color="Dept", hover_name="Name",
                         hover_data=["Job_Title", "Max_Jump_Period"],
                         labels={"Max_Jump_Pct": "Biggest jump (%)", "Max_Jump_Abs": "Biggest jump ($)"},
                         title="Biggest single-quarter raise: percent vs dollars")
        fig.update_layout(template="plotly_dark", paper_bgcolor="#161b22", plot_bgcolor="#161b22",
                          margin=dict(l=60, r=30, t=60, b=50), height=520, showlegend=False)
        fig.update_xaxes(tickformat=".0%")
        parts.append("<div class='chart'>" + chart(fig, 520) + "</div>")
        parts.append("<p class='note'>Top-left = small % but big dollars (senior staff). Bottom-right = huge % on a small base (often a promotion or reclassification).</p>")

    # ---------- 5. peer outliers ----------
    parts.append("<h2>5 · Paid far from peers (same title, same unit)</h2>")
    parts.append(f"<p class='note'>Robust z-score on the latest quarter, |z| &ge; {Z_OUTLIER}, "
                 f"only groups with &ge;{MIN_PEERS} people. These are the people whose pay doesn't look like their title.</p>")
    if not peers.empty:
        p = peers.reindex(peers["Robust_Z"].abs().sort_values(ascending=False).index)[
            ["Name", "Unit", "Dept", "Job_Title", "Pay", "Peer_Median", "Peer_N", "Diff_From_Median", "Robust_Z"]]
        p.columns = ["Name", "Unit", "Dept", "Job Title", "Pay", "Peer Median", "Peers", "Gap", "Z"]
        parts.append(table_html(p, 60, {"Pay": "${:,.0f}", "Peer Median": "${:,.0f}",
                                        "Gap": "${:+,.0f}", "Z": "{:+.1f}"}))
    else:
        parts.append("<p class='note'>No peer outliers at this threshold.</p>")

    # ---------- 6. never raised / frozen ----------
    parts.append("<h2>6 · Frozen pay &amp; cuts</h2>")
    if not trends.empty:
        fr = trends[(trends["N_Obs"] >= MIN_OBS) & (trends["N_Raises"] == 0)].sort_values("N_Obs", ascending=False)
        parts.append(f"<p class='note'>{len(fr):,} employees with &ge;{MIN_OBS} quarters of history and zero raises. "
                     f"Top 30 by quarters observed:</p>")
        if len(fr):
            t = fr.head(30)[["Name", "Dept", "Job_Title", "First_Period", "Last_Period", "N_Obs", "First_Pay", "Last_Pay", "N_Cuts"]]
            t.columns = ["Name", "Dept", "Job Title", "First", "Last", "Quarters", "Start Pay", "End Pay", "Cuts"]
            parts.append(table_html(t, 30, {"Start Pay": "${:,.0f}", "End Pay": "${:,.0f}"}))
        cuts = trends[trends["Max_Jump_Pct"] <= -RAISE_PCT].sort_values("Max_Jump_Pct")
        parts.append(f"<p class='note'>{len(cuts):,} employees took a cut of &ge;{RAISE_PCT*100:.0f}% in one quarter:</p>")
        if len(cuts):
            t = cuts.head(30)[["Name", "Dept", "Job_Title", "Max_Jump_Period", "Max_Jump_From", "Max_Jump_To", "Max_Jump_Pct"]]
            t.columns = ["Name", "Dept", "Job Title", "Quarter", "From", "To", "%"]
            parts.append(table_html(t, 30, {"From": "${:,.0f}", "To": "${:,.0f}", "%": "{:+.1%}"}))

    # ---------- 7. raise culture by department ----------
    parts.append("<h2>7 · Raise culture by department</h2>")
    parts.append("<p class='note'>Share of employees who got at least one raise, and the median raise size when they did.</p>")
    if not trends.empty:
        rc = trends[trends["N_Obs"] >= MIN_OBS].copy()
        rc["Got_Raise"] = rc["N_Raises"] > 0
        agg = rc.groupby("Dept").agg(
            Employees=("Key", "nunique"),
            Pct_Raised=("Got_Raise", "mean"),
            Median_Raise=("Max_Jump_Abs", "median"),
            Median_Raise_Pct=("Max_Jump_Pct", "median"),
        ).reset_index().sort_values("Pct_Raised")
        fig = px.bar(agg, x="Pct_Raised", y="Dept", orientation="h",
                     color="Median_Raise_Pct", color_continuous_scale="Viridis",
                     labels={"Pct_Raised": "% of staff who got a raise", "Dept": "",
                             "Median_Raise_Pct": "Median raise %"},
                     title="Who actually gets raises")
        fig.update_layout(template="plotly_dark", paper_bgcolor="#161b22", plot_bgcolor="#161b22",
                          margin=dict(l=10, r=30, t=60, b=40), height=max(400, 18 * len(agg)))
        fig.update_xaxes(tickformat=".0%")
        parts.append("<div class='chart'>" + chart(fig, 460) + "</div>")

    # ---------- 8. tenure vs pay ----------
    parts.append("<h2>8 · Tenure vs pay</h2>")
    parts.append("<p class='note'>Each dot is an employee; x = quarters they appear in the data (a proxy for tenure), y = latest salary.</p>")
    if not trends.empty:
        fig = px.scatter(trends, x="N_Obs", y="Last_Pay", color="Dept", hover_name="Name",
                         hover_data=["Job_Title"], opacity=0.6,
                         labels={"N_Obs": "Quarters observed", "Last_Pay": "Latest annual rate ($)"},
                         title="Tenure vs latest pay")
        fig.update_layout(template="plotly_dark", paper_bgcolor="#161b22", plot_bgcolor="#161b22",
                          margin=dict(l=60, r=30, t=60, b=50), height=520, showlegend=False)
        parts.append("<div class='chart'>" + chart(fig, 520) + "</div>")

    # ---------- 9. full flag list ----------
    parts.append("<h2>9 · Every flagged record</h2>")
    parts.append(f"<p class='note'>All anomalies in one table ({len(flags):,} rows, top 300 shown). "
                 f"Full list also written to <code>{OUT_FLAGS}</code>.</p>")
    if not flags.empty:
        parts.append(table_html(flags.sort_values(["Flag", "Value"], ascending=[True, False]), 300))

    parts.append(f"""<footer>
Built from the City of Charlotte Open Data Portal employee salary dataset (appended quarterly).
Annual rates only — no benefits, overtime or bonuses. Names are as published by the City.
Thresholds are set at the top of the script (RAISE_ABS, RAISE_PCT, MASSIVE_PCT, MASSIVE_ABS, Z_OUTLIER).
</footer></div>""")

    html = ("<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<title>Charlotte Salary Trends</title><style>" + CSS + "</style>"
            "<script src='https://cdn.plot.ly/plotly-2.35.2.min.js'></script></head><body>"
            + "".join(parts) + "</body></html>")
    return html


# ============================== MAIN ==============================
def main():
    ap = argparse.ArgumentParser(description="Charlotte employee salary dashboard")
    ap.add_argument("--csv", help="use a local CSV export instead of downloading")
    ap.add_argument("--refresh", action="store_true", help="force re-download")
    ap.add_argument("--out", default=OUT_HTML, help="output HTML path")
    args = ap.parse_args()

    df = clean(load_data(args.csv, args.refresh))
    print(f"Cleaned: {len(df):,} rows · {df['Key'].nunique():,} employees · "
          f"{df['Period'].nunique()} quarters ({df['Period'].min()} → {df['Period'].max()})")

    trends = employee_trends(df)
    peers = peer_outliers(df)
    depts = dept_summary(df)
    flags = build_flags(df, trends, peers)

    print(f"Trends: {len(trends):,} employees with 2+ quarters")
    print(f"Peer outliers: {len(peers):,} · Departments: {len(depts):,} · Flags: {len(flags):,}")

    if not flags.empty:
        flags.sort_values(["Flag", "Value"], ascending=[True, False]).to_csv(OUT_FLAGS, index=False)
        print(f"Wrote {OUT_FLAGS}")

    html = build_html(df, trends, peers, depts, flags)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"Wrote {args.out} ({len(html)/1e6:.1f} MB) — open it in your browser")


if __name__ == "__main__":
    sys.exit(main())
