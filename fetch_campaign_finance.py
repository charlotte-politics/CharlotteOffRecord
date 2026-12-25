"""Download campaign finance receipts for Charlotte council members from NCSBE with a live progress display.

    python fetch_campaign_finance.py --names "Smith" "Johnson"
    python fetch_campaign_finance.py --names-file council.txt --date-from 01/01/2015
    python fetch_campaign_finance.py --committees "COMMITTEE TO ELECT JANE DOE"

Step 1 (discover): POST cf.ncsbe.gov/CFOrgLkup/ by surname, parse the inline `var data = [...]` JSON.
Step 2 (drain):    POST cf.ncsbe.gov/CFTxnLkup/ExportResults/ with Params=<JSON>, filtered by exact CommitteeName.
Endpoints/fields come from third-party documentation of the portal; the first run is the real test.
Committees that raise/spend <= $10,000 file on paper with Mecklenburg BOE and will not appear here.
"""

import argparse
import csv
import io
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path

import pandas as pd
import requests
from urllib.parse import urljoin

HERE = Path(__file__).parent
BASE = "https://cf.ncsbe.gov"
RAW = HERE / "ncsbe_raw"
OUT = HERE / "ncsbe_receipts.csv"
COMMITTEES_OUT = HERE / "ncsbe_committees.csv"
session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (research script)"

RECEIPT_TYPES = ("'GEN ','OTLN','IND ','PPTY','CPCM','LOAN','RFND','INT ','NFPC','OUTS',"
                 "'GNS ','FRLN','CNRE','LEFO','EPPS','DEBT','DON ','BFND'")


def post(url, retries=4, **kw):
    for attempt in range(retries):
        try:
            r = session.post(url, timeout=120, **kw)
            r.raise_for_status()
            return r
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(2 * (attempt + 1))


def fmt_time(s):
    s = int(s)
    return f"{s // 60}:{s % 60:02d}"


def discover(surname, debug=False):
    """GET the form first (cookies + anti-forgery token + real field names), then POST it back."""
    from bs4 import BeautifulSoup
    url = BASE + "/CFOrgLkup/"
    page = session.get(url, timeout=120)
    page.raise_for_status()
    soup = BeautifulSoup(page.text, "html.parser")
    form = next((f for f in soup.find_all("form") if f.find("input", {"name": "Name"})), None) or soup.find("form")
    if form is None:
        raise RuntimeError("no <form> found on CFOrgLkup page (needs JavaScript?)")
    data = {}
    for i in form.find_all("input"):
        n = i.get("name")
        if not n:
            continue
        if i.get("type") in ("checkbox", "radio") and not i.has_attr("checked"):
            continue
        data[n] = i.get("value", "")
    if debug:
        print("  form fields:", {k: v[:20] for k, v in data.items()})
    data.update({"UseOrgName": "false", "UseCandName": "true", "UseInHouseName": "false",
                 "UseAcronym": "false", "Name": surname})
    action = urljoin(url, form.get("action") or url)
    r = session.post(action, data=data, timeout=120, headers={"Referer": url, "Origin": BASE})
    if r.status_code >= 400:
        print(f"  HTTP {r.status_code} from {action}; sent fields: {list(data)}")
        print("  response start:", r.text[:300].replace("\n", " "))
        r.raise_for_status()
    m = re.search(r"var\s+data\s*=\s*(\[.*?\])\s*;", r.text, re.S)
    return json.loads(m.group(1)) if m else []


def base_name(org_name):
    return re.sub(r"\s*\([^)]*\)\s*$", "", org_name).strip()


def drain(committee, date_from, date_to):
    params = {
        "ReceiptType": RECEIPT_TYPES, "ExpenditureType": "", "CommitteeType": "", "PartyType": "",
        "OfficeType": "", "CommitteeIDs": None, "CommitteeName": committee, "Cities": "",
        "Counties": "", "State": "", "ZipCodes": "", "DateFrom": date_from, "DateTo": date_to,
        "OrganizationName": "", "FirstName": "", "LastName": "", "NameSoundsLike": False,
        "NameIsOrg": False, "Purpose": "", "AmountFrom": "", "AmountTo": "", "JobProfession": "",
        "JobProfSoundsLike": False, "Employer": "", "EmployerSoundsLike": False,
        "PaymentType": "", "Page": 0, "Debug": False}
    r = post(BASE + "/CFTxnLkup/ExportResults/", data={"Params": json.dumps(params)})
    text = r.content.decode("utf-8-sig", errors="replace")
    if not text.lstrip().startswith(("Name", '"Name"')):
        raise RuntimeError(f"unexpected response for {committee!r}: {text[:120]!r}")
    return pd.read_csv(io.StringIO(text), dtype=str).fillna("")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--names", nargs="*", default=[], help="candidate surnames to discover")
    ap.add_argument("--names-file", help="text file, one surname per line")
    ap.add_argument("--committees", nargs="*", default=[], help="exact committee names (skip discovery)")
    ap.add_argument("--date-from", default="01/01/2000")
    ap.add_argument("--date-to", default=date.today().strftime("%m/%d/%Y"))
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--pick-all", action="store_true", help="keep every committee a surname matches")
    args = ap.parse_args()

    names = list(args.names)
    if args.names_file:
        names += [l.strip() for l in Path(args.names_file).read_text().splitlines() if l.strip()]

    found = []
    for i, n in enumerate(names, 1):
        hits = discover(n, args.debug)
        print(f"  discover {i}/{len(names)} {n}: {len(hits)} committee(s)")
        for h in hits:
            found.append({"search": n, **{k: h.get(k) for k in ("OrgName", "SBoEID", "CandName", "StatusDesc")}})
    if found:
        pd.DataFrame(found).to_csv(COMMITTEES_OUT, index=False)
        print(f"  wrote {COMMITTEES_OUT.name}: review it, then rerun with --committees "
              "to restrict to council committees" if not args.pick_all else "")

    targets = list(args.committees)
    if args.pick_all:
        targets += [base_name(f["OrgName"]) for f in found]
    if not targets:
        print("nothing to download: pass --committees (or --pick-all after discovery)")
        return
    targets = sorted(set(targets))

    RAW.mkdir(exist_ok=True)
    print(f"downloading receipts for {len(targets)} committee(s), {args.date_from} to {args.date_to}")
    frames, start, done, failed = [], time.time(), 0, []
    ex = ThreadPoolExecutor(max_workers=args.workers)
    try:
        futs = {ex.submit(drain, t, args.date_from, args.date_to): t for t in targets}
        for fut in as_completed(futs):
            t = futs[fut]
            done += 1
            try:
                df = fut.result()
                df.to_csv(RAW / (re.sub(r"\W+", "_", t)[:80] + ".csv"), index=False)
                frames.append(df)
                rows = len(df)
            except Exception as e:
                failed.append((t, str(e)[:100]))
                rows = 0
            bar = "#" * int(30 * done / len(targets))
            rate = done / max(time.time() - start, 0.1)
            print(f"\r  [{bar:<30}] {done}/{len(targets)}  last: {rows:,} rows  "
                  f"ETA {fmt_time((len(targets) - done) / rate)}   ", end="", flush=True)
    except KeyboardInterrupt:
        print("\n  stopped early, saving what was downloaded...")
        ex.shutdown(wait=False, cancel_futures=True)
    else:
        ex.shutdown()

    for t, e in failed:
        print(f"\n  FAILED {t}: {e}")
    if not frames:
        print("\n  no rows downloaded")
        return
    df = pd.concat(frames, ignore_index=True)
    before = len(df)
    df = df.drop_duplicates()
    if len(df) < before:
        print(f"\n  note: {before - len(df):,} repeated rows removed")
    df.to_csv(OUT, index=False)
    print(f"\n  wrote {OUT.name}: {len(df):,} rows")
    print("  columns: " + ", ".join(df.columns))


if __name__ == "__main__":
    main()
