"""Download Mecklenburg County Board of Elections campaign finance reports (city council etc.) with live progress.

    python fetch_meck_reports.py --list-candidates            # dump candidate ids + names
    python fetch_meck_reports.py --names "Ajmera" "Driggs"    # only matching candidates
    python fetch_meck_reports.py --id-range 1 1400            # brute-force ids if the dropdown parse fails
    python fetch_meck_reports.py --names Ajmera --parse       # also extract contribution rows from the PDFs

Site: https://apps.meckboe.org/candidatefinancereport_new.aspx (name dropdown)
      https://apps.meckboe.org/CandidateFinanceList_New.aspx?id=<id> (report list; links to PDFs under /Upload/)
URL shapes come from public search results; the HTML was not fetchable when this was written,
so selectors are deliberately loose. Check meck_candidates.csv and meck_report_index.csv on the first run.
"""

import argparse
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup

HERE = Path(__file__).parent
BASE = "https://apps.meckboe.org/"
PDF_DIR = HERE / "meck_pdfs"
CANDS = HERE / "meck_candidates.csv"
INDEX = HERE / "meck_report_index.csv"
OUT = HERE / "meck_contributions.csv"
session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (research script)"


def get(url, retries=4, **kw):
    for attempt in range(retries):
        try:
            r = session.get(url, timeout=120, **kw)
            r.raise_for_status()
            return r
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(2 * (attempt + 1))


def fmt_time(s):
    s = int(s)
    return f"{s // 60}:{s % 60:02d}"


def progress(done, total, start, label=""):
    rate = done / max(time.time() - start, 0.1)
    bar = "#" * int(30 * done / max(total, 1))
    print(f"\r  [{bar:<30}] {done:,}/{total:,} {label[:28]:<28} ETA {fmt_time((total - done) / rate if rate else 0)}   ",
          end="", flush=True)


def list_candidates():
    """Parse the name list page: dropdown <option value=id>, or links containing id=."""
    soup = BeautifulSoup(get(BASE + "candidatefinancereport_new.aspx").text, "html.parser")
    rows = {}
    for o in soup.find_all("option"):
        v = (o.get("value") or "").strip()
        if v.isdigit():
            rows[int(v)] = o.get_text(strip=True)
    for a in soup.find_all("a", href=True):
        m = re.search(r"id=(\d+)", a["href"])
        if m:
            rows[int(m.group(1))] = a.get_text(strip=True)
    return rows


def report_list(cid):
    soup = BeautifulSoup(get(BASE + f"CandidateFinanceList_New.aspx?id={cid}").text, "html.parser")
    text = soup.get_text(" ", strip=True)
    m = re.search(r"Candidate Name:\s*(.*?)\s*Report Name", text)
    name = m.group(1).strip() if m else ""
    out = []
    for tr in soup.find_all("tr"):
        a = tr.find("a", href=True)
        cells = [c.get_text(strip=True) for c in tr.find_all("td")]
        if a and ("Upload" in a["href"] or a["href"].lower().endswith(".pdf")):
            dates = re.findall(r"\d{2}/\d{2}/\d{4}", " ".join(cells))
            out.append({"candidate_id": cid, "candidate": name, "report": a.get_text(strip=True) or cells[0],
                        "due": dates[0] if dates else "", "filed": dates[1] if len(dates) > 1 else "",
                        "url": urljoin(BASE, a["href"])})
    return name, out


def download(row):
    dest = PDF_DIR / str(row["candidate_id"]) / re.sub(r"[^\w.\-]+", "_", row["url"].rsplit("/", 1)[-1])
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(get(row["url"]).content)
    return dest


DATE = re.compile(r"\d{2}/\d{2}/\d{4}")
AMT = re.compile(r"\$?\s*([\d,]+\.\d{2})")


def parse_pdf(path, meta):
    """Tables first; if none, fall back to text lines holding a date and an amount.
    Also writes the raw text to meck_text/ so the layout can be inspected."""
    import pdfplumber
    rows, chars = [], 0
    txt_dir = HERE / "meck_text"
    txt_dir.mkdir(exist_ok=True)
    pages_txt = []
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, 1):
            text = page.extract_text() or ""
            chars += len(text)
            pages_txt.append(f"=== page {pno} ===\n{text}")
            found = False
            for table in page.extract_tables():
                for r in table:
                    joined = " | ".join((c or "").replace("\n", " ").strip() for c in r)
                    if DATE.search(joined) and AMT.search(joined):
                        rows.append({**meta, "page": pno, "source": "table", "row": joined})
                        found = True
            if not found:
                for line in text.splitlines():
                    if DATE.search(line) and AMT.search(line):
                        rows.append({**meta, "page": pno, "source": "text", "row": line.strip()})
    (txt_dir / (Path(path).stem + ".txt")).write_text("\n".join(pages_txt), encoding="utf-8")
    if chars == 0:
        print(f"\n  {Path(path).name}: no text layer (scanned image?) - needs OCR")
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list-candidates", action="store_true")
    ap.add_argument("--names", nargs="*", default=[], help="substring match on candidate name")
    ap.add_argument("--id-range", nargs=2, type=int, metavar=("LO", "HI"))
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--parse", action="store_true")
    args = ap.parse_args()

    if args.id_range:
        ids = {i: "" for i in range(args.id_range[0], args.id_range[1] + 1)}
    else:
        ids = list_candidates()
        pd.DataFrame(sorted(ids.items()), columns=["candidate_id", "name"]).to_csv(CANDS, index=False)
        print(f"{len(ids):,} candidates on the name list -> {CANDS.name}")
        if args.list_candidates:
            return
        if args.names:
            keys = [n.lower() for n in args.names]
            ids = {i: n for i, n in ids.items() if any(k in n.lower() for k in keys)}
            print(f"  {len(ids)} match {args.names}")

    index, start, done = [], time.time(), 0
    ex = ThreadPoolExecutor(max_workers=args.workers)
    try:
        futs = {ex.submit(report_list, i): i for i in ids}
        for fut in as_completed(futs):
            done += 1
            try:
                name, rows = fut.result()
                if not args.names or not args.id_range or any(k.lower() in name.lower() for k in args.names) or not args.names:
                    index += rows
            except Exception:
                pass
            progress(done, len(ids), start, "indexing reports")
    except KeyboardInterrupt:
        print("\n  stopped early")
        ex.shutdown(wait=False, cancel_futures=True)
    else:
        ex.shutdown()
    if args.id_range and args.names:
        index = [r for r in index if any(k.lower() in r["candidate"].lower() for k in args.names)]
    if not index:
        print("\n  no reports found")
        return
    idx = pd.DataFrame(index).drop_duplicates("url")
    idx.to_csv(INDEX, index=False)
    print(f"\n  wrote {INDEX.name}: {len(idx):,} reports for {idx.candidate.nunique()} candidates")

    rows = idx.to_dict("records")
    paths, start, done = {}, time.time(), 0
    ex = ThreadPoolExecutor(max_workers=args.workers)
    try:
        futs = {ex.submit(download, r): r for r in rows}
        for fut in as_completed(futs):
            done += 1
            try:
                paths[futs[fut]["url"]] = fut.result()
            except Exception:
                pass
            progress(done, len(rows), start, "downloading PDFs")
    except KeyboardInterrupt:
        print("\n  stopped early")
        ex.shutdown(wait=False, cancel_futures=True)
    else:
        ex.shutdown()
    print(f"\n  {len(paths):,}/{len(rows):,} PDFs in {PDF_DIR.name}/")

    if args.parse:
        out = []
        for i, r in enumerate(rows, 1):
            p = paths.get(r["url"])
            if p:
                try:
                    out += parse_pdf(p, {k: r[k] for k in ("candidate", "report", "filed", "url")})
                except Exception as e:
                    print(f"\n  parse failed {p.name}: {e}")
            progress(i, len(rows), start, "parsing")
        pd.DataFrame(out).to_csv(OUT, index=False)
        print(f"\n  wrote {OUT.name}: {len(out):,} candidate rows (raw table rows; clean before analysis)")


if __name__ == "__main__":
    main()
