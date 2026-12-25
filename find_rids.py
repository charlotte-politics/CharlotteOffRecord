"""Fill the rids column of council_roster.csv from each member's committee page.

For each member, open Campaign Document Search by Entity, search the surname, open the committee, and paste
the address-bar URL (looks like https://cf.ncsbe.gov/CFOrgLkup/DocumentGeneralResult/?SID=...&OGID=...)
into the committee_url column. Then:
    python find_rids.py            # fills rids
    python council_trace.py        # downloads and builds the ledgers
Use --all-docs to include non-disclosure rows that have a DATA link.
"""
import argparse
import re
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

import pandas as pd
import requests
from bs4 import BeautifulSoup

HERE = Path(__file__).parent
ROSTER = HERE / "council_roster.csv"
session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (research script)"


def find(url, all_docs):
    soup = BeautifulSoup(session.get(url, timeout=120).text, "html.parser")
    out = []
    for tr in soup.find_all("tr"):
        a = next((x for x in tr.find_all("a", href=True) if re.search(r"rid=\d+", x["href"], re.I)), None)
        if not a:
            continue
        text = tr.get_text(" ", strip=True)
        if not all_docs and "Disclosure Report" not in text:
            continue
        out.append(re.search(r"rid=(\d+)", a["href"], re.I).group(1))
    if not out:
        out = re.findall(r"RID=(\d+)", session.get(url, timeout=120).text, re.I)
    return sorted(set(out), key=int)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all-docs", action="store_true")
    args = ap.parse_args()
    r = pd.read_csv(ROSTER, dtype=str, encoding="utf-8-sig").fillna("")
    for col in ("committee_url", "rids"):
        if col not in r.columns:
            r[col] = ""
            print(f"added missing column: {col}")
    if not r["committee_url"].str.strip().any():
        print("no committee_url values filled in council_roster.csv; add them first")
        r.to_csv(ROSTER, index=False, encoding="utf-8-sig")
        return
    for i, row in r.iterrows():
        if not row["committee_url"].strip():
            continue
        ids = find(row["committee_url"].strip(), args.all_docs)
        r.at[i, "rids"] = " ".join(ids)
        print(f"{row['member']}: {len(ids)} reports")
    r.to_csv(ROSTER, index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    main()
