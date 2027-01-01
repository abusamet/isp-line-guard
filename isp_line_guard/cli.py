# SPDX-License-Identifier: MIT
"""Command line interface for ISP Line Guard."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from .core import (audit, parse_handovers, parse_payments, parse_subscribers,
                   read_csv_text, render_csv, render_text)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="isp-line-guard",
        description="Offline audit of local ISP subscriber billing from CSV exports.")
    sub = parser.add_subparsers(dest="command", required=True)
    a = sub.add_parser("audit", help="Audit subscribers, payments and collector handovers")
    a.add_argument("--subscribers", required=True, help="Subscribers CSV path")
    a.add_argument("--payments", required=True, help="Payments CSV path")
    a.add_argument("--handovers", help="Optional collector cash handovers CSV path")
    a.add_argument("--today", help="Audit date YYYY-MM-DD (default: today)")
    a.add_argument("--grace-days", type=int, default=0,
                   help="Days after expiry before a line counts as expired-but-active")
    a.add_argument("--lang", choices=["en", "bn"], default="en",
                   help="Language for reminder drafts")
    a.add_argument("--json", action="store_true", help="Print JSON instead of text")
    a.add_argument("--csv-out", help="Also write the per-subscriber CSV report here")
    a.add_argument("--strict", action="store_true",
                   help="Exit 2 when any critical issue is found")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        subscribers = parse_subscribers(read_csv_text(Path(args.subscribers).read_text(encoding="utf-8-sig")))
        payments = parse_payments(read_csv_text(Path(args.payments).read_text(encoding="utf-8-sig")))
        handovers = (parse_handovers(read_csv_text(Path(args.handovers).read_text(encoding="utf-8-sig")))
                     if args.handovers else [])
        today = date.fromisoformat(args.today) if args.today else None
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not subscribers:
        print("error: no subscribers found in the subscribers CSV", file=sys.stderr)
        return 1
    report = audit(subscribers, payments, handovers, today=today,
                   grace_days=max(0, args.grace_days))
    if args.csv_out:
        Path(args.csv_out).write_text(render_csv(report), encoding="utf-8")
    if args.json:
        print(json.dumps(report.to_dict(args.lang), ensure_ascii=False, indent=2))
    else:
        print(render_text(report, args.lang), end="")
    if args.strict and report.critical_count:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
