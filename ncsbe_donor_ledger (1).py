"""Build donor ledgers from ncsbe_report_receipts.csv (output of fetch_ncsbe_reports.py).

    python ncsbe_donor_ledger.py
    python ncsbe_donor_ledger.py --vendors vendors.csv     # needs a vendor_name column

Writes (in ./ledger_out): donor_ledger.csv, cross_committee_donors.csv, employer_breakdown.csv,
profession_breakdown.csv, committee_summary.csv, review_possible_duplicates.csv, ledger.xlsx
"""
import argparse
import re
from difflib import SequenceMatcher
from pathlib import Path

import pandas as pd

HERE = Path(__file__).parent
SRC = HERE / "ncsbe_report_receipts.csv"
OUT = HERE / "ledger_out"

SUFFIX = r"\b(LLC|L L C|INC|INCORPORATED|CORP|CORPORATION|CO|COMPANY|LLP|PLLC|PA|PC|LP|LTD)\b"
ENTITY = re.compile(SUFFIX + r"|\b(PAC|COMMITTEE|PARTNERS|GROUP|ASSOCIATES|PROPERTIES|HOLDINGS|BANK|LAW|FIRM|REALTY|"
                    r"DEVELOPMENT|ASSOCIATION|UNION|FUND|PARTY|CAUCUS)\b")
HONORIFIC = {"JR", "SR", "II", "III", "IV", "MR", "MRS", "MS", "DR"}


def clean(s):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s,&]", " ", str(s).upper())).strip()


def norm_name(name):
    n = clean(name)
    if not n:
        return ""
    if ENTITY.search(n):
        return re.sub(r"\s+", " ", re.sub(SUFFIX, "", n.replace(",", " "))).strip()
    if "," in n:
        last, _, first = n.partition(",")
        n = f"{first.strip()} {last.strip()}"
    parts = [p for p in n.split() if p not in HONORIFIC]
    return f"{parts[0]} {parts[-1]}" if len(parts) >= 2 else " ".join(parts)


def mode(s):
    s = s[s.str.strip() != ""]
    return s.mode().iat[0] if len(s.mode()) else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vendors")
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)

    r = pd.read_csv(SRC, dtype=str).fillna("")
    r["amount"] = pd.to_numeric(r["Amount"], errors="coerce").fillna(0)
    r["date"] = pd.to_datetime(r["Date"], errors="coerce")
    start = len(r)

    # prior-period carry-over rows and the same transaction repeated in amended reports
    r = r[r["Is Prior"].str.lower().isin(["", "false", "0", "no", "n"])]
    r = r.sort_values("filed", key=lambda s: pd.to_datetime(s, errors="coerce")).drop_duplicates(
        ["committee", "Group ID"], keep="last")
    print(f"{start:,} rows -> {len(r):,} after removing prior-period and repeated rows")

    r["aggregated"] = r["Name"].str.upper().str.startswith("AGGREGATED")
    agg = r[r["aggregated"]]
    itm = r[~r["aggregated"]].copy()
    itm["donor"] = itm["Name"].map(norm_name)
    itm["is_entity"] = itm["Name"].map(lambda s: bool(ENTITY.search(clean(s))))
    itm["zip5"] = itm["Full Zip"].str[:5]
    itm["donor_key"] = itm["donor"] + "|" + itm["zip5"].where(~itm["is_entity"], "")

    ledger = (itm.groupby(["committee", "donor_key"]).agg(
        donor=("donor", "first"), is_entity=("is_entity", "first"), total=("amount", "sum"), gifts=("amount", "size"),
        first=("date", "min"), last=("date", "max"), city=("City", mode), zip=("zip5", mode),
        profession=("Profession", mode), employer=("Employers Name", mode),
        name_variants=("Name", lambda s: " ; ".join(sorted(set(s))[:5]))).reset_index()
        .drop(columns="donor_key").sort_values(["committee", "total"], ascending=[True, False]))
    ledger.to_csv(OUT / "donor_ledger.csv", index=False)

    cross = (itm.groupby("donor").agg(committees=("committee", "nunique"), total=("amount", "sum"),
             names=("committee", lambda s: " ; ".join(sorted(set(s))))).query("committees > 1")
             .sort_values("total", ascending=False))
    cross.to_csv(OUT / "cross_committee_donors.csv")

    emp = itm.groupby(["committee", "Employers Name"]).amount.sum().reset_index().sort_values(
        ["committee", "amount"], ascending=[True, False])
    prof = itm.groupby(["committee", "Profession"]).amount.sum().reset_index().sort_values(
        ["committee", "amount"], ascending=[True, False])
    emp.to_csv(OUT / "employer_breakdown.csv", index=False)
    prof.to_csv(OUT / "profession_breakdown.csv", index=False)

    summ = pd.DataFrame({
        "itemized_total": itm.groupby("committee").amount.sum(),
        "itemized_donors": itm.groupby("committee").donor_key.nunique(),
        "aggregated_total": agg.groupby("committee").amount.sum(),
        "aggregated_gifts": agg.groupby("committee").size()}).fillna(0)
    summ["share_untraceable"] = (summ.aggregated_total / (summ.itemized_total + summ.aggregated_total)).round(3)
    summ.to_csv(OUT / "committee_summary.csv")
    print(summ.to_string())

    names = sorted(itm["donor"].unique())
    rev = [(a, b) for i, a in enumerate(names) for b in names[i + 1:i + 40]
           if a[:1] == b[:1] and SequenceMatcher(None, a, b).ratio() > 0.88]
    pd.DataFrame(rev, columns=["name_a", "name_b"]).to_csv(OUT / "review_possible_duplicates.csv", index=False)

    if args.vendors:
        v = pd.read_csv(args.vendors, dtype=str).fillna("")
        v["donor"] = v["vendor_name"].map(norm_name)
        ledger.merge(v[["donor", "vendor_name"]].drop_duplicates(), on="donor").to_csv(
            OUT / "donors_who_are_vendors.csv", index=False)

    with pd.ExcelWriter(OUT / "ledger.xlsx") as w:
        ledger.to_excel(w, sheet_name="ledger", index=False)
        cross.to_excel(w, sheet_name="cross_committee")
        summ.to_excel(w, sheet_name="summary")
        emp.to_excel(w, sheet_name="employers", index=False)
    print(f"wrote files in {OUT.name}/")


if __name__ == "__main__":
    main()
