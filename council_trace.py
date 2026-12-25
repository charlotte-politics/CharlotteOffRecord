"""Run the whole council trace from council_roster.csv.

Fill the `rids` column (space-separated report ids from the NCSBE search, one cell per member), then:
    python council_trace.py
Needs fetch_ncsbe_reports.py and ncsbe_donor_ledger.py in the same folder.
Writes council_out/: member_summary.csv, member_donor_ledger.csv, cross_member_donors.csv
"""
import subprocess
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).parent
OUT = HERE / "council_out"


def main():
    roster = pd.read_csv(HERE / "council_roster.csv", dtype=str, encoding="utf-8-sig").fillna("")
    rid_member = {}
    for _, r in roster.iterrows():
        for rid in r["rids"].split():
            rid_member[rid] = r["member"]
    if not rid_member:
        raise SystemExit("no report ids in council_roster.csv (fill the rids column)")

    subprocess.run([sys.executable, str(HERE / "fetch_ncsbe_reports.py"), "--rids", *rid_member], check=True)
    subprocess.run([sys.executable, str(HERE / "ncsbe_donor_ledger.py")], check=True)

    OUT.mkdir(exist_ok=True)
    idx = pd.read_csv(HERE / "ncsbe_report_index.csv", dtype=str)
    idx["member"] = idx["rid"].map(rid_member)
    cm = idx.drop_duplicates("committee").set_index("committee")["member"]
    seat = roster.set_index("member")["seat"]

    led = pd.read_csv(HERE / "ledger_out" / "donor_ledger.csv", dtype={"zip": str})
    led.insert(0, "member", led["committee"].map(cm))
    led.insert(1, "seat", led["member"].map(seat))
    led.to_csv(OUT / "member_donor_ledger.csv", index=False)

    summ = pd.read_csv(HERE / "ledger_out" / "committee_summary.csv")
    summ.insert(0, "member", summ["committee"].map(cm))
    summ.insert(1, "seat", summ["member"].map(seat))
    summ["reports_pulled"] = summ["committee"].map(idx.groupby("committee").size())
    summ.to_csv(OUT / "member_summary.csv", index=False)

    cross = (led.groupby("donor").agg(members=("member", "nunique"), total=("total", "sum"),
             who=("member", lambda s: " ; ".join(sorted(set(s.dropna()))))).query("members > 1")
             .sort_values("total", ascending=False))
    cross.to_csv(OUT / "cross_member_donors.csv")

    missing = sorted(set(roster["member"]) - set(summ["member"].dropna()))
    print(summ.to_string(index=False))
    if missing:
        print("\nno data yet for:", ", ".join(missing))
    print(f"\nwrote files in {OUT.name}/")


if __name__ == "__main__":
    main()
