#!/usr/bin/env python3
"""
CMS pay dashboard builder
-------------------------
Reads a CMS salary CSV and writes ONE self-contained HTML dashboard
(no internet, no server, no libraries in the browser).

Usage:
    python cms_pay_dashboard_builder.py data-PtraM.csv cms_pay_dashboard.html

Needs: pandas, numpy  (pip install pandas numpy)

The HTML it writes embeds the JSON payload and the whole UI (six tabs:
Overview, By school, Outliers, Distributions, Job titles, Full roster).
"""

import json
import sys
import math

import pandas as pd
import numpy as np


# ----------------------------------------------------------------- helpers
def family(pos: str) -> str:
    """Broad job family = text before the first comma."""
    return pos.split(",")[0].strip()


def band_counts(series, edges):
    out = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        n = int(((series >= lo) & (series < hi)).sum())
        if hi >= 1e8:
            label = f"${lo/1000:.0f}k+"
        elif hi <= 100:
            label = f"${lo:.0f}-${hi:.0f}/hr"
        else:
            label = f"${lo/1000:.0f}k-${hi/1000:.0f}k"
        out.append(dict(label=label, n=n))
    return out


def load(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    df.columns = [c.strip() for c in df.columns]
    for c in ("Name", "School", "Position"):
        df[c] = df[c].astype(str).str.strip()
    df["Salary"] = pd.to_numeric(df["Salary"], errors="coerce")
    df["Hourly rate"] = pd.to_numeric(df["Hourly rate"], errors="coerce")
    return df


# ----------------------------------------------------------------- analytics
def build(df: pd.DataFrame) -> dict:
    sal = df[df["Salary"].notna()].copy()
    hou = df[df["Hourly rate"].notna()].copy()

    # ---- one record per person (salaried first, then hourly)
    people = []
    for _, r in sal.iterrows():
        people.append(dict(
            Name=r["Name"], School=r["School"], Position=r["Position"],
            pay_type="salaried", pay=float(r["Salary"]),
            implied_annual=float(r["Salary"]), family=family(r["Position"]),
        ))
    for _, r in hou.iterrows():
        people.append(dict(
            Name=r["Name"], School=r["School"], Position=r["Position"],
            pay_type="hourly", pay=float(r["Hourly rate"]),
            implied_annual=round(float(r["Hourly rate"]) * 2080, 0),
            family=family(r["Position"]),
        ))

    # ---- per-title stats, salaried and hourly kept separate
    stats = {}
    for pos, g in sal.groupby("Position"):
        stats[("salaried", pos)] = dict(
            n=len(g), mean=g["Salary"].mean(),
            std=g["Salary"].std(), median=g["Salary"].median(),
        )
    for pos, g in hou.groupby("Position"):
        stats[("hourly", pos)] = dict(
            n=len(g), mean=g["Hourly rate"].mean(),
            std=g["Hourly rate"].std(), median=g["Hourly rate"].median(),
        )

    # ---- outliers: |z| >= 2.5 against own title, title needs >= 3 people
    flags = []
    for p in people:
        st = stats.get((p["pay_type"], p["Position"]))
        if not st or st["n"] < 3 or not st["std"]:
            continue
        z = (p["pay"] - st["mean"]) / st["std"]
        if abs(z) >= 2.5:
            flags.append(dict(
                Name=p["Name"], School=p["School"], Position=p["Position"],
                pay_type=p["pay_type"], pay=p["pay"], z=round(z, 2),
                n=st["n"], median=round(st["median"], 2),
                over_pct=round((p["pay"] - st["median"]) / st["median"] * 100, 1),
            ))
    flags.sort(key=lambda f: -abs(f["z"]))

    # ---- single-person spikes: top earner far above the runner-up
    spikes = []
    for pay_type, col, frame in (("salaried", "Salary", sal),
                                 ("hourly", "Hourly rate", hou)):
        for pos, g in frame.groupby("Position"):
            if len(g) < 3:
                continue
            v = np.sort(g[col].values)[::-1]
            gap = v[0] - v[1]
            if gap > (15000 if pay_type == "salaried" else 8):
                top = g.loc[g[col].idxmax()]
                spikes.append(dict(
                    Name=top["Name"], School=top["School"], Position=pos,
                    pay_type=pay_type, pay=float(v[0]), next_pay=float(v[1]),
                    gap=round(float(gap), 2), n=len(g),
                ))
    spikes.sort(key=lambda s: -s["gap"])

    # ---- distributions
    hist = band_counts(sal["Salary"],
                       [0, 40000, 50000, 60000, 70000, 80000, 100000, 150000, 1e9])
    hhist = band_counts(hou["Hourly rate"],
                        [0, 15, 18, 20, 22, 25, 30, 40, 1e9])
    clusters = [dict(pay=float(k), n=int(v))
                for k, v in sal["Salary"].value_counts().head(12).items()]

    # ---- job title tables
    tg = sal.groupby("Position")["Salary"].agg(
        ["count", "median", "min", "max", "mean"])
    top_titles = [
        dict(Position=i, n=int(r["count"]), median=float(r["median"]),
             mean=float(r["mean"]), max=float(r["max"]))
        for i, r in tg[tg["count"] >= 3].sort_values("median", ascending=False)
        .head(25).iterrows()
    ]
    spread = [
        dict(Position=i, n=int(r["count"]), min=float(r["min"]),
             max=float(r["max"]), median=float(r["median"]),
             spread=float(r["max"] - r["min"]))
        for i, r in tg[tg["count"] >= 5].iterrows()
    ]
    spread.sort(key=lambda x: -x["spread"])

    # ---- school aggregates (drives the By school tab)
    st = sal[sal["Position"].str.startswith("Teacher")]
    school_teacher = sorted(
        (dict(School=i, n=int(g["Salary"].count()),
              mean=float(g["Salary"].mean()), median=float(g["Salary"].median()))
         for i, g in st.groupby("School") if g["Salary"].count() >= 20),
        key=lambda x: -x["mean"],
    )
    school_hourly = sorted(
        (dict(School=i, n=int(g["Hourly rate"].count()),
              mean=float(g["Hourly rate"].mean()), median=float(g["Hourly rate"].median()))
         for i, g in hou.groupby("School") if g["Hourly rate"].count() >= 15),
        key=lambda x: -x["mean"],
    )

    # ---- leaderboards
    top_people = [
        dict(Name=r["Name"], School=r["School"], Position=r["Position"],
             pay=float(r["Salary"]))
        for _, r in sal.nlargest(25, "Salary").iterrows()
    ]
    top_hourly = [
        dict(Name=r["Name"], School=r["School"], Position=r["Position"],
             pay=float(r["Hourly rate"]),
             implied_annual=round(float(r["Hourly rate"]) * 2080))
        for _, r in hou.nlargest(15, "Hourly rate").iterrows()
    ]

    # ---- headline numbers
    summary = dict(
        rows=int(len(df)), salaried=int(len(sal)), hourly=int(len(hou)),
        titles=int(df["Position"].nunique()), locations=int(df["School"].nunique()),
        med_salary=float(sal["Salary"].median()),
        mean_salary=float(sal["Salary"].mean()),
        p99=float(sal["Salary"].quantile(0.99)),
        max_salary=float(sal["Salary"].max()),
        min_salary=float(sal["Salary"].min()),
        med_hourly=float(hou["Hourly rate"].median()),
        mean_hourly=float(hou["Hourly rate"].mean()),
        max_hourly=float(hou["Hourly rate"].max()),
        total_payroll=float(sal["Salary"].sum()),
        flag_count=len(flags), spike_count=len(spikes),
        over150k=int((sal["Salary"] > 150000).sum()),
        over200k=int((sal["Salary"] > 200000).sum()),
        rotc_max=float(sal[sal["Position"].str.contains("ROTC")]["Salary"].max()),
        teacher_max=float(st["Salary"].max()),
        teacher_over90k=int((st["Salary"] > 90000).sum()),
        dup_names=int(df["Name"].duplicated().sum()),
    )

    return dict(
        summary=summary, hist=hist, hhist=hhist, top_titles=top_titles,
        spread=spread, school_teacher=school_teacher, school_hourly=school_hourly,
        top_people=top_people, top_hourly=top_hourly, clusters=clusters,
        flags=flags, spikes=spikes, people=people,
    )


# ----------------------------------------------------------------- html shell
# shell.html sits next to this script and holds the whole UI (CSS + JS)
# with a /*__PAYLOAD__*/ marker where the JSON data goes.
import os

def main():
    src = sys.argv[1] if len(sys.argv) > 1 else "data-PtraM.csv"
    out = sys.argv[2] if len(sys.argv) > 2 else "cms_pay_dashboard.html"
    here = os.path.dirname(os.path.abspath(__file__))
    shell_path = os.path.join(here, "shell.html")
    if not os.path.exists(shell_path):
        sys.exit("shell.html not found next to this script")
    data = build(load(src))
    payload = "const D = " + json.dumps(data, separators=(",", ":")) + ";"
    shell = open(shell_path, encoding="utf-8").read()
    html = shell.replace("/*__PAYLOAD__*/", payload)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(html)
    print(f"wrote {out} ({len(html)/1e6:.2f} MB)")

if __name__ == "__main__":
    main()
