#!/usr/bin/env python
"""
build_grants.py - Charlotte grant funding dashboard builder.

Reads two CSVs from the same folder and writes one self-contained HTML file
with all data hardcoded (no server, no fetch, no cache needed).

    python build_grants.py

Inputs
------
grants_programs.csv    one row per grant program / fiscal year
    program, category, agency, fiscal_year, amount,
    recipients_published, source_url, as_of

grants_recipients.csv  one row per award
    program, recipient, amount, fiscal_year, district, category,
    source_url, notes

Output
------
charlotte_grants_dashboard.html
"""

import json
import os
import statistics
import sys
from collections import defaultdict
from datetime import datetime

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
PROGRAMS_CSV = os.path.join(HERE, "grants_programs.csv")
RECIPIENTS_CSV = os.path.join(HERE, "grants_recipients.csv")
OUT_HTML = os.path.join(HERE, "charlotte_grants_dashboard.html")

CATEGORY_LABELS = {
    "arts": "Arts & Culture",
    "small_business": "Small Business",
    "nonprofit": "Nonprofits",
    "neighborhood": "Neighborhoods",
    "housing": "Housing",
    "infrastructure": "Infrastructure",
    "": "Uncategorized",
}

PROGRAM_COLS = [
    "program", "category", "agency", "fiscal_year", "amount",
    "recipients_published", "source_url", "as_of",
]
RECIPIENT_COLS = [
    "program", "recipient", "amount", "fiscal_year", "district",
    "category", "source_url", "notes",
]


def load(path, cols):
    if not os.path.exists(path):
        sys.exit("Missing %s - put it next to build_grants.py" % os.path.basename(path))
    df = pd.read_csv(path, dtype=str).fillna("")
    for c in cols:
        if c not in df.columns:
            df[c] = ""
    for c in df.columns:
        df[c] = df[c].astype(str).str.strip()
    return df[cols]


def num(series):
    return pd.to_numeric(series.replace("", "0"), errors="coerce").fillna(0)


def money(v):
    return "${:,.0f}".format(v)


def outlier_flags(rows):
    """Flag awards far off their program's median (needs 3+ awards)."""
    by_prog = defaultdict(list)
    for r in rows:
        if r["amount"] > 0:
            by_prog[r["program"]].append(r["amount"])
    flags = {}
    for prog, vals in by_prog.items():
        if len(vals) < 3:
            continue
        med = statistics.median(vals)
        if med <= 0:
            continue
        for r in rows:
            if r["program"] == prog and r["amount"] > 0:
                ratio = r["amount"] / med
                if ratio >= 2.0:
                    flags[r["id"]] = "high"
                elif ratio <= 0.5:
                    flags[r["id"]] = "low"
    return flags


def build():
    programs = load(PROGRAMS_CSV, PROGRAM_COLS)
    recipients = load(RECIPIENTS_CSV, RECIPIENT_COLS)

    programs["amount"] = num(programs["amount"])
    programs["fiscal_year"] = programs["fiscal_year"].replace("", "n/a")
    programs["category_label"] = programs["category"].map(
        lambda c: CATEGORY_LABELS.get(c, c.title() if c else "Uncategorized")
    )

    recipients["amount"] = num(recipients["amount"])
    recipients["fiscal_year"] = recipients["fiscal_year"].replace("", "n/a")
    recipients["district"] = recipients["district"].replace("", "Unassigned")
    recipients["category_label"] = recipients["category"].map(
        lambda c: CATEGORY_LABELS.get(c, c.title() if c else "Uncategorized")
    )
    recipients["id"] = ["r%d" % i for i in range(len(recipients))]

    # category falls back to the program's category when the award row is blank
    prog_cat = dict(zip(programs["program"], programs["category"]))
    for i, r in recipients.iterrows():
        if not r["category"]:
            recipients.at[i, "category"] = prog_cat.get(r["program"], "")
            recipients.at[i, "category_label"] = CATEGORY_LABELS.get(
                recipients.at[i, "category"], "Uncategorized"
            )

    flags = outlier_flags(recipients.to_dict("records"))
    recipients["flag"] = recipients["id"].map(lambda i: flags.get(i, ""))

    # ---- aggregates -------------------------------------------------------
    total_program_dollars = float(programs["amount"].sum())
    total_award_dollars = float(recipients["amount"].sum())

    by_category = (
        programs.groupby("category_label", as_index=False)["amount"].sum()
        .sort_values("amount", ascending=False)
    )
    by_year = (
        programs.groupby("fiscal_year", as_index=False)["amount"].sum()
        .sort_values("fiscal_year")
    )
    by_program = (
        recipients.groupby("program", as_index=False)
        .agg(awards=("recipient", "count"), dollars=("amount", "sum"))
        .sort_values("dollars", ascending=False)
    )

    # programs with no published recipient list = the transparency gap
    gaps = programs[
        ~programs["recipients_published"].str.lower().isin(["yes", "partial"])
    ]
    gap_rows = [
        {
            "program": r["program"],
            "category": r["category_label"],
            "agency": r["agency"] or "—",
            "amount": float(r["amount"]),
            "source_url": r["source_url"],
        }
        for _, r in gaps.iterrows()
    ]

    # ---- payload ----------------------------------------------------------
    payload = {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "totals": {
            "program_dollars": total_program_dollars,
            "award_dollars": total_award_dollars,
            "programs": int(programs["program"].nunique()),
            "awards": int(len(recipients)),
            "gaps": int(len(gap_rows)),
        },
        "programs": [
            {
                "program": r["program"],
                "category": r["category_label"],
                "agency": r["agency"],
                "year": r["fiscal_year"],
                "amount": float(r["amount"]),
                "published": r["recipients_published"],
                "source": r["source_url"],
                "as_of": r["as_of"],
            }
            for _, r in programs.iterrows()
        ],
        "awards": [
            {
                "id": r["id"],
                "program": r["program"],
                "recipient": r["recipient"],
                "amount": float(r["amount"]),
                "year": r["fiscal_year"],
                "district": r["district"],
                "category": r["category_label"],
                "source": r["source_url"],
                "notes": r["notes"],
                "flag": r["flag"],
            }
            for _, r in recipients.iterrows()
        ],
        "by_category": [
            {"label": r["category_label"], "amount": float(r["amount"])}
            for _, r in by_category.iterrows()
        ],
        "by_year": [
            {"label": r["fiscal_year"], "amount": float(r["amount"])}
            for _, r in by_year.iterrows()
        ],
        "by_program": [
            {"label": r["program"], "awards": int(r["awards"]), "amount": float(r["dollars"])}
            for _, r in by_program.iterrows()
        ],
        "gaps": gap_rows,
    }

    html = TEMPLATE.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False))
    with open(OUT_HTML, "w", encoding="utf-8") as f:
        f.write(html)

    print("Wrote %s" % OUT_HTML)
    print("  programs: %d   awards: %d" % (payload["totals"]["programs"], payload["totals"]["awards"]))
    print("  program dollars: %s   award dollars: %s"
          % (money(total_program_dollars), money(total_award_dollars)))
    print("  programs with no published recipient list: %d" % len(gap_rows))
    print("  outlier-flagged awards: %d" % sum(1 for a in payload["awards"] if a["flag"]))


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Charlotte Grant Funding Dashboard</title>
<style>
  :root{
    --bg:#0f1417; --panel:#161d21; --panel2:#1d262b; --line:#2a363c;
    --text:#e8eef1; --muted:#93a4ad; --accent:#4fd1a5; --accent2:#7aa2f7;
    --warn:#f0b429; --bad:#ef6f6c;
  }
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--text);
    font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
  header{padding:22px 24px 14px;border-bottom:1px solid var(--line);background:var(--panel)}
  h1{margin:0 0 4px;font-size:21px;letter-spacing:-.2px}
  .sub{color:var(--muted);font-size:13px}
  main{max-width:1180px;margin:0 auto;padding:20px 24px 60px}
  .cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin-bottom:22px}
  .card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
  .card .k{font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted)}
  .card .v{font-size:22px;font-weight:650;margin-top:6px}
  .card .n{font-size:12px;color:var(--muted);margin-top:2px}
  h2{font-size:15px;text-transform:uppercase;letter-spacing:.07em;color:var(--muted);
    margin:26px 0 10px;font-weight:600}
  .panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px}
  .bars{display:grid;gap:10px}
  .bar-row{display:grid;grid-template-columns:190px 1fr 110px;gap:10px;align-items:center;font-size:13px}
  .bar-track{background:var(--panel2);border-radius:5px;height:20px;overflow:hidden}
  .bar-fill{height:100%;background:linear-gradient(90deg,var(--accent),var(--accent2));border-radius:5px}
  .bar-val{text-align:right;color:var(--muted);font-variant-numeric:tabular-nums}
  .controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-bottom:12px}
  select,input[type=search]{background:var(--panel2);color:var(--text);border:1px solid var(--line);
    border-radius:7px;padding:7px 10px;font-size:13px;min-width:150px}
  input[type=search]{min-width:230px}
  table{width:100%;border-collapse:collapse;font-size:13px}
  th,td{padding:8px 10px;text-align:left;border-bottom:1px solid var(--line)}
  th{color:var(--muted);font-weight:600;font-size:11px;text-transform:uppercase;letter-spacing:.06em;
    cursor:pointer;user-select:none;white-space:nowrap}
  th:hover{color:var(--text)}
  td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
  tbody tr:hover{background:var(--panel2)}
  .tag{display:inline-block;padding:1px 7px;border-radius:20px;font-size:11px;
    border:1px solid var(--line);color:var(--muted)}
  .flag-high{color:var(--warn);font-weight:700}
  .flag-low{color:var(--accent2);font-weight:700}
  .gap-list{display:grid;gap:8px}
  .gap{display:grid;grid-template-columns:1fr auto;gap:10px;padding:10px 12px;
    background:var(--panel2);border-radius:8px;border-left:3px solid var(--warn)}
  .gap .p{font-weight:600}
  .gap .m{font-size:12px;color:var(--muted)}
  a{color:var(--accent2);text-decoration:none}
  a:hover{text-decoration:underline}
  .empty{color:var(--muted);padding:18px;text-align:center;font-size:13px}
  footer{margin-top:34px;padding-top:14px;border-top:1px solid var(--line);
    color:var(--muted);font-size:12px}
  @media(max-width:720px){
    .bar-row{grid-template-columns:120px 1fr 90px}
    .cards{grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
  }
</style>
</head>
<body>
<header>
  <h1>Charlotte Grant Funding Dashboard</h1>
  <div class="sub" id="subline"></div>
</header>
<main>
  <div class="cards" id="cards"></div>

  <h2>Dollars by category</h2>
  <div class="panel"><div class="bars" id="catbars"></div></div>

  <h2>Dollars by fiscal year</h2>
  <div class="panel"><div class="bars" id="yearbars"></div></div>

  <h2>Awards by program</h2>
  <div class="panel"><div class="bars" id="progbars"></div></div>

  <h2>Recipients</h2>
  <div class="controls">
    <input type="search" id="q" placeholder="Search recipient or program…">
    <select id="fCat"><option value="">All categories</option></select>
    <select id="fYear"><option value="">All years</option></select>
    <select id="fDist"><option value="">All districts</option></select>
    <span class="sub" id="count"></span>
  </div>
  <div class="panel" style="padding:0;overflow:auto">
    <table id="tbl">
      <thead><tr>
        <th data-k="recipient">Recipient</th>
        <th data-k="program">Program</th>
        <th data-k="category">Category</th>
        <th data-k="year">FY</th>
        <th data-k="district">District</th>
        <th data-k="amount" class="num">Amount</th>
        <th data-k="source">Source</th>
      </tr></thead>
      <tbody></tbody>
    </table>
    <div class="empty" id="noRows" style="display:none">No awards match those filters.</div>
  </div>

  <h2>Transparency gaps — programs with no published recipient list</h2>
  <div class="panel"><div class="gap-list" id="gaps"></div></div>

  <footer id="foot"></footer>
</main>

<script>
const DATA = __PAYLOAD__;

const money = v => "$" + Math.round(v).toLocaleString("en-US");
const moneyShort = v => v >= 1e6 ? "$" + (v/1e6).toFixed(2) + "M"
                    : v >= 1e3 ? "$" + (v/1e3).toFixed(0) + "K" : money(v);

document.getElementById("subline").textContent =
  "Built " + DATA.generated + " · " + DATA.totals.programs + " programs · " +
  DATA.totals.awards + " awards · figures from City of Charlotte budget documents and news releases";

const cards = [
  ["Program dollars tracked", money(DATA.totals.program_dollars), "adopted or announced totals"],
  ["Award dollars itemized", money(DATA.totals.award_dollars), DATA.totals.awards + " individual awards"],
  ["Programs tracked", DATA.totals.programs, "across " + DATA.by_category.length + " categories"],
  ["Programs with no recipient list", DATA.totals.gaps, "published data gap"]
];
document.getElementById("cards").innerHTML = cards.map(c =>
  `<div class="card"><div class="k">${c[0]}</div><div class="v">${c[1]}</div><div class="n">${c[2]}</div></div>`
).join("");

function bars(el, rows, labelKey, valKey){
  const max = Math.max(...rows.map(r => r[valKey]), 1);
  el.innerHTML = rows.map(r => `
    <div class="bar-row">
      <div title="${r[labelKey]}">${r[labelKey]}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${(r[valKey]/max*100).toFixed(1)}%"></div></div>
      <div class="bar-val">${moneyShort(r[valKey])}</div>
    </div>`).join("") || '<div class="empty">No data</div>';
}
bars(document.getElementById("catbars"), DATA.by_category, "label", "amount");
bars(document.getElementById("yearbars"), DATA.by_year, "label", "amount");
bars(document.getElementById("progbars"), DATA.by_program, "label", "amount");

// filters
const uniq = k => [...new Set(DATA.awards.map(a => a[k]))].sort();
const fill = (id, vals) => {
  const s = document.getElementById(id);
  vals.forEach(v => { const o = document.createElement("option"); o.value = v; o.textContent = v; s.appendChild(o); });
};
fill("fCat", uniq("category"));
fill("fYear", uniq("year"));
fill("fDist", uniq("district"));

let sortKey = "amount", sortDir = -1;
const state = { q:"", cat:"", year:"", dist:"" };

function render(){
  const rows = DATA.awards.filter(a => {
    if (state.cat && a.category !== state.cat) return false;
    if (state.year && a.year !== state.year) return false;
    if (state.dist && a.district !== state.dist) return false;
    if (state.q){
      const q = state.q.toLowerCase();
      if (!a.recipient.toLowerCase().includes(q) && !a.program.toLowerCase().includes(q)) return false;
    }
    return true;
  }).sort((x,y) => {
    const a = x[sortKey], b = y[sortKey];
    if (typeof a === "number") return (a - b) * sortDir;
    return String(a).localeCompare(String(b)) * sortDir;
  });

  document.getElementById("count").textContent =
    rows.length + " of " + DATA.awards.length + " awards · " + money(rows.reduce((s,r)=>s+r.amount,0));
  document.getElementById("noRows").style.display = rows.length ? "none" : "block";

  document.querySelector("#tbl tbody").innerHTML = rows.map(a => `
    <tr>
      <td>${a.recipient}${a.notes ? ` <span class="tag" title="${a.notes}">note</span>` : ""}</td>
      <td>${a.program}</td>
      <td><span class="tag">${a.category}</span></td>
      <td>${a.year}</td>
      <td>${a.district}</td>
      <td class="num">${a.amount ? money(a.amount) : "—"}
        ${a.flag === "high" ? '<span class="flag-high" title="at least 2x the program median">▲</span>' : ""}
        ${a.flag === "low" ? '<span class="flag-low" title="at most half the program median">▼</span>' : ""}</td>
      <td>${a.source ? `<a href="${a.source}" target="_blank" rel="noopener">source</a>` : "—"}</td>
    </tr>`).join("");
}

document.getElementById("q").addEventListener("input", e => { state.q = e.target.value; render(); });
document.getElementById("fCat").addEventListener("change", e => { state.cat = e.target.value; render(); });
document.getElementById("fYear").addEventListener("change", e => { state.year = e.target.value; render(); });
document.getElementById("fDist").addEventListener("change", e => { state.dist = e.target.value; render(); });

document.querySelectorAll("#tbl th").forEach(th => th.addEventListener("click", () => {
  const k = th.dataset.k;
  sortDir = (sortKey === k) ? -sortDir : (k === "amount" ? -1 : 1);
  sortKey = k; render();
}));

document.getElementById("gaps").innerHTML = DATA.gaps.map(g => `
  <div class="gap">
    <div>
      <div class="p">${g.program}</div>
      <div class="m">${g.category} · ${g.agency}${g.amount ? " · " + money(g.amount) : ""}</div>
    </div>
    <div>${g.source_url ? `<a href="${g.source_url}" target="_blank" rel="noopener">source</a>` : ""}</div>
  </div>`).join("") || '<div class="empty">Every tracked program has a published recipient list.</div>';

document.getElementById("foot").innerHTML =
  "Sources: City of Charlotte Adopted Budget, Strategy &amp; Budget Financial Partners page, " +
  "Charlotte Economic Development and City News releases, Community Impact Grants page. " +
  "Award amounts marked “up to” are multi-year ceilings. Figures are as published; verify against the linked source before citing.";
render();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    build()
