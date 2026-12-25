#!/usr/bin/env python3
"""
CMS pay-by-location dashboard builder.
Usage:  python build_loc.py data-PtraM.csv cms_pay_by_location.html
Needs:  pandas, numpy
"""
import json, os, sys
import pandas as pd
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))

def level_of(school: str) -> str:
    s = school.lower()
    if "high" in s: return "High"
    if "middle" in s: return "Middle"
    if "elementary" in s or "montessori" in s or "academy" in s: return "Elementary"
    return "Other school"

def load(path):
    df = pd.read_csv(path)
    df.columns = [c.strip() for c in df.columns]
    for c in ("Name", "School", "Position"):
        df[c] = df[c].astype(str).str.strip()
    df["Salary"] = pd.to_numeric(df["Salary"], errors="coerce")
    df["Hourly rate"] = pd.to_numeric(df["Hourly rate"], errors="coerce")
    return df

def build(df):
    sal = df[df["Salary"].notna()].copy()
    hou = df[df["Hourly rate"].notna()].copy()
    sal["lvl"] = sal["School"].map(level_of)
    hou["lvl"] = hou["School"].map(level_of)

    people = []
    for _, r in sal.iterrows():
        people.append(dict(Name=r["Name"], School=r["School"], Position=r["Position"],
                           pay_type="salaried", pay=float(r["Salary"]), lvl=r["lvl"]))
    for _, r in hou.iterrows():
        people.append(dict(Name=r["Name"], School=r["School"], Position=r["Position"],
                           pay_type="hourly", pay=float(r["Hourly rate"]), lvl=r["lvl"]))

    # ---- schools: teachers only, 20+ staff
    t = sal[sal["Position"].str.startswith("Teacher")]
    schools = []
    for school, g in t.groupby("School"):
        if len(g) < 20: continue
        schools.append(dict(
            School=school, lvl=level_of(school), n=int(len(g)),
            mean=float(g["Salary"].mean()), med=float(g["Salary"].median()),
            lo=round(float((g["Salary"] <= 55000).mean() * 100), 1),
            hi=round(float((g["Salary"] >= 80000).mean() * 100), 1),
        ))
    # residual vs bottom-step share
    if len(schools) >= 3:
        x = np.array([s["lo"] for s in schools]); y = np.array([s["mean"] for s in schools])
        b, a = np.polyfit(x, y, 1)
        pred = a + b * x
        ss_res = float(((y - pred) ** 2).sum()); ss_tot = float(((y - y.mean()) ** 2).sum())
        r2 = 1 - ss_res / ss_tot if ss_tot else 0.0
        for s, p in zip(schools, pred):
            s["resid"] = round(s["mean"] - float(p), 0)
        # z within level
        for s in schools:
            peers = [q["mean"] for q in schools if q["lvl"] == s["lvl"]]
            if len(peers) > 1:
                mu, sd = float(np.mean(peers)), float(np.std(peers))
                s["z"] = round((s["mean"] - mu) / sd, 2) if sd else 0.0
            else:
                s["z"] = 0.0
    else:
        r2 = 0.0
        for s in schools:
            s["resid"] = 0.0; s["z"] = 0.0
    schools.sort(key=lambda s: -s["mean"])

    # ---- drill: top titles per school
    drill = {}
    for school, g in t.groupby("School"):
        agg = g.groupby("Position")["Salary"].agg(["count", "mean", "median"]).sort_values("count", ascending=False).head(8)
        drill[school] = [dict(Position=i, n=int(r["count"]), mean=float(r["mean"]), med=float(r["median"]))
                         for i, r in agg.iterrows()]

    # ---- salaried by location
    sal_locs = []
    for school, g in sal.groupby("School"):
        if len(g) < 20: continue
        sal_locs.append(dict(School=school, lvl=level_of(school), n=int(len(g)),
                             mean=float(g["Salary"].mean()), med=float(g["Salary"].median()),
                             tot=float(g["Salary"].sum())))
    sal_locs.sort(key=lambda x: -x["mean"])

    # ---- hourly by location
    hou_locs = []
    for school, g in hou.groupby("School"):
        if len(g) < 15: continue
        hou_locs.append(dict(School=school, lvl=level_of(school), n=int(len(g)),
                             mean=float(g["Hourly rate"].mean()), med=float(g["Hourly rate"].median())))
    hou_locs.sort(key=lambda x: -x["mean"])

    # ---- off-step flags: title median + rare value + 20% deviation
    step_flags = []
    for pos, g in sal.groupby("Position"):
        if len(g) < 5: continue
        med = float(g["Salary"].median())
        counts = g["Salary"].value_counts()
        for _, r in g.iterrows():
            pay = float(r["Salary"])
            if counts.get(pay, 0) >= 5: continue
            dev = (pay - med) / med * 100 if med else 0
            if abs(dev) >= 20:
                step_flags.append(dict(Name=r["Name"], School=r["School"], Position=pos,
                                       pay=pay, median=med, dev=round(dev, 1), n=int(len(g))))
    step_flags.sort(key=lambda f: -abs(f["dev"]))

    summary = dict(
        rows=int(len(df)), salaried=int(len(sal)), hourly=int(len(hou)),
        titles=int(df["Position"].nunique()), locations=int(df["School"].nunique()),
        med_salary=float(sal["Salary"].median()), mean_salary=float(sal["Salary"].mean()),
        max_salary=float(sal["Salary"].max()), med_hourly=float(hou["Hourly rate"].median()),
        max_hourly=float(hou["Hourly rate"].max()), total_payroll=float(sal["Salary"].sum()),
        teacher_mean=float(t["Salary"].mean()), teacher_median=float(t["Salary"].median()),
        teacher_payroll=float(t["Salary"].sum()), n_schools=len(schools),
        spread=float(schools[0]["mean"] - schools[-1]["mean"]) if schools else 0.0,
        lo_max=float(max((s["lo"] for s in schools), default=0)),
        lo_min=float(min((s["lo"] for s in schools), default=0)),
        over150k=int((sal["Salary"] > 150000).sum()),
        over200k=int((sal["Salary"] > 200000).sum()),
        r2=round(float(r2), 3),
    )

    return dict(summary=summary, schools=schools, sal_locs=sal_locs, hou_locs=hou_locs,
                drill=drill, step_flags=step_flags, people=people)

def main():
    src = sys.argv[1] if len(sys.argv) > 1 else "data-PtraM.csv"
    out = sys.argv[2] if len(sys.argv) > 2 else "cms_pay_by_location.html"
    shell_path = os.path.join(HERE, "shell_loc.html")
    if not os.path.exists(shell_path):
        sys.exit("shell_loc.html not found next to this script")
    data = build(load(src))
    payload = "const D = " + json.dumps(data, separators=(",", ":")) + ";"
    shell = open(shell_path, encoding="utf-8").read()
    if "/*__PAYLOAD__*/" not in shell:
        sys.exit("shell_loc.html is missing the /*__PAYLOAD__*/ marker")
    html = shell.replace("/*__PAYLOAD__*/", payload)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(html)
    print(f"wrote {out} ({len(html)/1e6:.2f} MB)")

if __name__ == "__main__":
    main()
