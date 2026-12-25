"""Download NCSBE report exports (receipts + expenditures) by report id with live progress.

    python fetch_ncsbe_reports.py --rids 234170 231797
    python fetch_ncsbe_reports.py --rid-range 234000 234400 --match "AJMERA" "FOR CHARLOTTE"

Each export is a GET to
  https://cf.ncsbe.gov/CFOrgLkup/ReportDetail?handler=Export&RID=<id>&TP=ALL&sid=&cn=
which returns one CSV with quoted section headers ("COVER", "SUMMARY", "RECEIPTS", "EXPENDITURES"...).
Find a report's RID by opening a committee's report in Campaign Document Search by Entity (DATA view);
the RID is in the address bar. RIDs are global (all committees share one counter), so --rid-range with
--match scans many unrelated reports; keep ranges small.
"""

import argparse
import csv
import io
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd
import requests

HERE = Path(__file__).parent
URL = "https://cf.ncsbe.gov/CFOrgLkup/ReportDetail"
RAW = HERE / "ncsbe_report_csv"
OUT_REC = HERE / "ncsbe_report_receipts.csv"
OUT_EXP = HERE / "ncsbe_report_expenditures.csv"
OUT_REPORTS = HERE / "ncsbe_report_index.csv"
session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (research script)"


def fmt_time(s):
    s = int(s)
    return f"{s // 60}:{s % 60:02d}"


def get_export(rid, retries=3):
    for attempt in range(retries):
        try:
            r = session.get(URL, params={"handler": "Export", "RID": rid, "TP": "ALL", "sid": "", "cn": ""}, timeout=120)
            if r.status_code in (400, 404):
                return None
            r.raise_for_status()
            text = r.content.decode("utf-8-sig", errors="replace")
            return text if text.lstrip().startswith('"') else None
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(2 * (attempt + 1))


def split_sections(text):
    sections, name, buf = {}, None, []
    for line in text.splitlines():
        if re.fullmatch(r'"[A-Z _&/\-]+"', line.strip()):
            if name:
                sections[name] = buf
            name, buf = line.strip().strip('"'), []
        elif name and line.strip():
            buf.append(line)
    if name:
        sections[name] = buf
    return {k: pd.read_csv(io.StringIO("\n".join(v)), dtype=str).fillna("") for k, v in sections.items() if v}


def work(rid):
    text = get_export(rid)
    if not text:
        return rid, None
    RAW.mkdir(exist_ok=True)
    (RAW / f"{rid}.csv").write_text(text, encoding="utf-8")
    return rid, split_sections(text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rids", nargs="*", type=int, default=[])
    ap.add_argument("--rid-range", nargs=2, type=int, metavar=("LO", "HI"))
    ap.add_argument("--match", nargs="*", default=[], help="keep reports whose committee name contains any of these")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    rids = list(args.rids)
    if args.rid_range:
        rids += range(args.rid_range[0], args.rid_range[1] + 1)
    if not rids:
        ap.error("give --rids or --rid-range")

    keys = [m.lower() for m in args.match]
    index, rec, exp = [], [], []
    start, done, empty = time.time(), 0, 0
    ex = ThreadPoolExecutor(max_workers=args.workers)
    try:
        futs = [ex.submit(work, r) for r in rids]
        for fut in as_completed(futs):
            done += 1
            try:
                rid, secs = fut.result()
            except Exception:
                secs = None
            if not secs:
                empty += 1
            else:
                cover = secs.get("COVER", pd.DataFrame())
                cname = cover["Committee Name"].iat[0] if "Committee Name" in cover and len(cover) else ""
                if not keys or any(k in cname.lower() for k in keys):
                    meta = {"rid": rid, "committee": cname,
                            "report": cover["Report Type"].iat[0] if "Report Type" in cover and len(cover) else "",
                            "filed": cover["Date Filed"].iat[0] if "Date Filed" in cover and len(cover) else ""}
                    index.append({**meta, "sections": ",".join(secs)})
                    for k, df in secs.items():
                        if k.startswith("RECEIPT"):
                            rec.append(df.assign(**meta))
                        elif k.startswith("EXPENDITURE"):
                            exp.append(df.assign(**meta))
            rate = done / max(time.time() - start, 0.1)
            bar = "#" * int(30 * done / len(rids))
            print(f"\r  [{bar:<30}] {done:,}/{len(rids):,}  kept {len(index)}  ETA {fmt_time((len(rids) - done) / rate)}   ",
                  end="", flush=True)
    except KeyboardInterrupt:
        print("\n  stopped early, saving what was downloaded...")
        ex.shutdown(wait=False, cancel_futures=True)
    else:
        ex.shutdown()

    print(f"\n  {empty:,} ids returned nothing")
    if not index:
        print("  no reports kept")
        return
    pd.DataFrame(index).to_csv(OUT_REPORTS, index=False)
    for rows, out in ((rec, OUT_REC), (exp, OUT_EXP)):
        if rows:
            df = pd.concat(rows, ignore_index=True).drop_duplicates()
            df.to_csv(out, index=False)
            print(f"  wrote {out.name}: {len(df):,} rows")
    print(f"  wrote {OUT_REPORTS.name}: {len(index)} reports")


if __name__ == "__main__":
    main()
