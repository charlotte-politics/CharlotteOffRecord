"""One command: find every council member's committee and reports on NCSBE, download, build ledgers.

One-time setup:
    pip install playwright
    python -m playwright install chromium
Run:
    python council_auto.py                    # all members in council_roster.csv
    python council_auto.py --only Ajmera      # just matching members
    python council_auto.py --show             # watch the browser (debugging)
The NCSBE search page needs JavaScript, so this drives a real browser. If a step finds nothing it saves
debug_<member>.html and debug_<member>.png next to the script; send me those.
"""
import argparse
import re
from pathlib import Path

import pandas as pd
from playwright.sync_api import sync_playwright

import council_trace

HERE = Path(__file__).parent
ROSTER = HERE / "council_roster.csv"
BASE = "https://cf.ncsbe.gov/CFOrgLkup/"


def tokens(member):
    parts = re.sub(r"[^\w\s\-]", " ", member).split()
    parts = [p for p in parts if p.lower() not in {"jr", "sr", "ii", "iii"}]
    return parts[0].lower(), parts[-1].lower()


def dump(page, member, why):
    stem = HERE / ("debug_" + re.sub(r"\W+", "_", member))
    stem.with_suffix(".html").write_text(page.content(), encoding="utf-8")
    page.screenshot(path=str(stem.with_suffix(".png")))
    print(f"    {why}; saved {stem.name}.html/.png")


def search(page, last):
    page.goto(BASE, wait_until="networkidle")
    box = page.locator("input[type=text]:visible").first
    box.fill(last)
    for label in ("Candidate", "candidate", "Last Name"):
        try:
            page.get_by_label(re.compile(label, re.I)).first.check(timeout=1500)
            break
        except Exception:
            pass
    box.press("Enter")
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1500)


def committee_links(page, first, last):
    out = {}
    for tr in page.locator("tr").all():
        txt = tr.inner_text().lower()
        if last not in txt:
            continue
        for a in tr.locator("a[href]").all():
            h = a.get_attribute("href") or ""
            if re.search(r"DocumentGeneralResult|SID=", h, re.I):
                out[h] = " ".join(txt.split())
    return out


def report_ids(page, url):
    page.goto(url if url.startswith("http") else BASE.rstrip("/") + "/" + url.lstrip("/"), wait_until="networkidle")
    ids = []
    for tr in page.locator("tr").all():
        if "disclosure report" not in tr.inner_text().lower():
            continue
        for a in tr.locator("a[href]").all():
            m = re.search(r"rid=(\d+)", a.get_attribute("href") or "", re.I)
            if m:
                ids.append(m.group(1))
    return sorted(set(ids), key=int)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", default=[])
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--skip-run", action="store_true", help="only fill rids, do not download")
    args = ap.parse_args()

    roster = pd.read_csv(ROSTER, dtype=str, encoding="utf-8-sig").fillna("")
    for c in ("committee_url", "rids", "note"):
        if c not in roster:
            roster[c] = ""

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.show)
        page = browser.new_page()
        for i, row in roster.iterrows():
            m = row["member"]
            if args.only and not any(o.lower() in m.lower() for o in args.only):
                continue
            if row["rids"].strip():
                print(f"{m}: already has {len(row['rids'].split())} report ids, skipping")
                continue
            first, last = tokens(m)
            print(f"{m}: searching '{last}'")
            try:
                search(page, last)
                links = committee_links(page, first, last)
                if not links:
                    dump(page, m, "no committee rows matched")
                    continue
                ids, names = set(), []
                for href, txt in links.items():
                    got = report_ids(page, href)
                    if got:
                        ids.update(got)
                        names.append(txt[:60])
                    search(page, last)
                roster.at[i, "rids"] = " ".join(sorted(ids, key=int))
                roster.at[i, "note"] = "; ".join(names)[:200]
                print(f"    {len(ids)} reports from {len(names)} committee(s): {roster.at[i, 'note']}")
                if not ids:
                    dump(page, m, "committees found but no report links")
            except Exception as e:
                dump(page, m, f"error {type(e).__name__}: {str(e)[:80]}")
        browser.close()

    roster.to_csv(ROSTER, index=False, encoding="utf-8-sig")
    print("\nCheck the `note` column in council_roster.csv: surname matches can include non-Charlotte candidates.")
    if not args.skip_run:
        council_trace.main()


if __name__ == "__main__":
    main()
