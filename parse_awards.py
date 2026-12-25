#!/usr/bin/env python
"""
parse_awards.py - turn a pasted award list into grants_recipients.csv rows.

Paste the recipient list from a City of Charlotte news release (or a Legistar
attachment) into a plain text file, one recipient per line, then run:

    python parse_awards.py awards_raw.txt --program "Creative Growth Grants" --year 2025 --category arts

Amounts are picked up when a line has one ($25,000, $25,000.00, 25,000, etc.).
Lines with no amount get 0 and a note, so you can fill them in later. Nothing
is guessed: a line that does not look like a recipient is skipped and reported.

Output is appended to grants_recipients.csv (header written if the file is new).
"""

import argparse
import csv
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "grants_recipients.csv")

HEADER = [
    "program", "recipient", "amount", "fiscal_year", "district",
    "category", "source_url", "notes",
]

# $1,234 / $1,234.56 / 1,234 / 1234.00
AMOUNT_RE = re.compile(r"\$\s?([0-9][0-9,]*(?:\.[0-9]{1,2})?)")
BARE_AMOUNT_RE = re.compile(r"(?<![\w.])([0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{1,2})?)(?![\w])")

# lines that are page furniture, not recipients
SKIP_RE = re.compile(
    r"^\s*(page\s+\d+|city of charlotte|for immediate release|contact:|media contact|"
    r"###|--|\d+\s*$|appendix|attachment|source:)", re.I
)

# a recipient line usually has letters and is not a sentence of running text
SENTENCE_RE = re.compile(r"[.!?]\s")


def clean(line):
    line = line.replace("\u00a0", " ").strip()
    line = re.sub(r"^[\-\*\u2022\u25cf\u25aa]\s*", "", line)   # bullets
    line = re.sub(r"^\d+[\.\)]\s*", "", line)                  # "1. Name"
    return line.strip(" \t|")


def parse_amount(line):
    m = AMOUNT_RE.search(line)
    if m:
        return float(m.group(1).replace(",", "")), m.group(0)
    m = BARE_AMOUNT_RE.search(line)
    if m:
        return float(m.group(1).replace(",", "")), m.group(0)
    return 0.0, ""


def parse_line(line):
    """Return (recipient, amount, note) or None if the line is not a recipient."""
    if not line or len(line) < 3:
        return None
    if SKIP_RE.match(line):
        return None
    if not re.search(r"[A-Za-z]", line):
        return None
    if SENTENCE_RE.search(line) and len(line.split()) > 12:
        return None

    amount, raw = parse_amount(line)
    recipient = line
    if raw:
        recipient = line.replace(raw, " ")
    # split on tab / pipe / dash separators used in tables
    recipient = re.split(r"\t|\s\|\s|\s+[-\u2013\u2014]\s+", recipient)[0]
    recipient = re.sub(r"\s{2,}", " ", recipient).strip(" ,;:-")
    if len(recipient) < 3 or not re.search(r"[A-Za-z]", recipient):
        return None
    note = "" if amount else "amount not stated in source"
    return recipient, amount, note


def main():
    ap = argparse.ArgumentParser(description="Parse a pasted award list into recipient CSV rows.")
    ap.add_argument("source", help="text file with one recipient per line")
    ap.add_argument("--program", required=True)
    ap.add_argument("--year", default="")
    ap.add_argument("--category", default="")
    ap.add_argument("--district", default="")
    ap.add_argument("--url", default="")
    ap.add_argument("--dry-run", action="store_true", help="print rows, do not write")
    args = ap.parse_args()

    if not os.path.exists(args.source):
        sys.exit("No such file: %s" % args.source)

    with open(args.source, encoding="utf-8", errors="replace") as f:
        lines = [clean(l) for l in f]

    rows, skipped = [], 0
    for line in lines:
        got = parse_line(line)
        if not got:
            if line:
                skipped += 1
            continue
        recipient, amount, note = got
        rows.append({
            "program": args.program,
            "recipient": recipient,
            "amount": ("%d" % amount) if amount else "",
            "fiscal_year": args.year,
            "district": args.district,
            "category": args.category,
            "source_url": args.url,
            "notes": note,
        })

    if not rows:
        sys.exit("No recipient lines found in %s" % args.source)

    total = sum(float(r["amount"] or 0) for r in rows)
    print("parsed %d recipients, %d lines skipped, $%s total" % (len(rows), skipped, format(total, ",.0f")))
    for r in rows[:10]:
        print("  %-45s %s" % (r["recipient"][:45], ("$%s" % format(float(r["amount"]), ",.0f")) if r["amount"] else "-"))
    if len(rows) > 10:
        print("  ... %d more" % (len(rows) - 10))

    if args.dry_run:
        return

    new_file = not os.path.exists(OUT)
    with open(OUT, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HEADER)
        if new_file:
            w.writeheader()
        w.writerows(rows)
    print("appended to %s" % OUT)


if __name__ == "__main__":
    main()
