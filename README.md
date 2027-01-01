<p align="center"><img src="assets/banner.svg" alt="ISP Line Guard" width="100%"></p>

<h1 align="center">ISP Line Guard</h1>

<p align="center"><strong>Stop billing leaks in your local internet business — an offline CSV audit for Bangladesh ISPs.</strong></p>

<p align="center">
  <img src="https://img.shields.io/badge/license-MIT-green" alt="License: MIT">
  <img src="https://img.shields.io/github/actions/workflow/status/abusamet/isp-line-guard/ci.yml?branch=main&label=CI" alt="CI">
  <img src="https://img.shields.io/badge/version-0.1.0-blue" alt="Version 0.1.0">
  <img src="https://img.shields.io/badge/python-3.9%2B-yellow" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/PRs-welcome-brightgreen" alt="PRs Welcome">
</p>

## Why This Exists

A small ISP in Bangladesh rarely loses money on bandwidth first. It loses money in the notebook: a subscriber keeps using the line eleven days after expiry because cutoff depends on a lineman's visit, a paid customer gets cut off by mistake and calls angry, a collector hands over less cash than the notebook says he collected, a reseller's commission is argued from memory, and a new connection is never billed at all. Hosted billing platforms solve this for operators who can adopt them — but many local operators still run on spreadsheets and collector notebooks, and they need an audit they can run today, offline, on the files they already have.

ISP Line Guard reads three CSV exports — subscribers, payments, and optional collector cash handovers — and produces one action list: who to restore, who to collect from, whose line to review for suspension, which collector is short, and what each reseller is owed. It never touches your router, RADIUS server, or payment gateway, and it never disconnects anyone: suspension stays a human decision, because a CSV can be stale.

## Key Features

- **Revenue-leak detection** — `EXPIRED_BUT_ACTIVE` lines with the exact taka at risk, plus a configurable grace period.
- **Wrong-cutoff protection** — `PAID_BUT_SUSPENDED` subscribers who paid, are in date, and should be restored first.
- **Payment integrity** — partial and overpaid bills, duplicate TrxIDs that must never be credited twice, possible duplicate payments, payments for unknown or disconnected subscribers, and future-dated payments.
- **Collector cash reconciliation** — cash collected this period vs cash handed over, per collector, with shortfall and excess flags. Mobile-money payments are excluded, because only cash needs a physical handover.
- **Reseller settlement** — billed, collected, due, collection rate, and commission due per reseller or area agent.
- **Silent-churn and sharing signals** — never-billed new connections, long-unpaid active lines, duplicate/invalid/missing phone numbers, and device counts above the allowed limit as a shared-line suspect flag.
- **Bangla-ready** — Bangla digits in fees and phone numbers are understood, `+880` numbers are normalised, and reminder drafts come in English or Bangla with phone numbers masked in every report.
- **Automation-friendly** — text, JSON, and CSV output, and a `--strict` exit code (`2`) when any critical issue exists. Zero dependencies, Python 3.9+ standard library only.

## Architecture

<p align="center"><img src="assets/architecture.svg" alt="ISP Line Guard architecture" width="100%"></p>

Your three CSV exports flow into a single audit engine (`isp_line_guard/core.py`) that joins subscribers to payments, applies the leak, cutoff, duplicate, collector, and reseller rules, and emits an action list with verdicts (`RESTORE_REVIEW`, `SUSPEND_REVIEW`, `INVESTIGATE`, `COLLECT`, `REVIEW`, `OK`), reminder drafts, and summaries. Nothing leaves your machine.

## Quick Start

```bash
git clone https://github.com/abusamet/isp-line-guard.git
cd isp-line-guard
python -m isp_line_guard audit \
  --subscribers examples/subscribers.csv \
  --payments examples/payments.csv \
  --handovers examples/handovers.csv \
  --today 2027-01-01
```

Verified output on the bundled fictional example data:

```text
ISP line guard — audit for 2027-01-01
Subscribers: 6 (active 4, suspended 1, disconnected 1)
Billed 3500 taka | collected 1950 | due 1550 | collection rate 55.7%
Revenue at risk (expired but active): 600 taka | wrong cutoffs: 1

Subscribers needing action:
- S002 Fatema Begum [018****002] SUSPEND_REVIEW balance 600 taka flags: EXPIRED_BUT_ACTIVE, NEVER_BILLED, LONG_UNPAID
- S003 Arif Chowdhury [019****003] RESTORE_REVIEW balance 0 taka flags: PAID_BUT_SUSPENDED
- S004 Nusrat Jahan [016****004] COLLECT balance 350 taka flags: DUE_SOON, PARTIAL_PAYMENT, SHARED_LINE_SUSPECT
...
Collectors:
- Karim: cash collected 800 taka, handed over 800, shortfall 0
- Selim: cash collected 350 taka, handed over 300, shortfall 50
```

More options:

```bash
# Bangla reminder drafts, CSV action list, fail automation on critical issues
python -m isp_line_guard audit --subscribers subscribers.csv --payments payments.csv \
  --handovers handovers.csv --lang bn --csv-out action-list.csv --strict

# JSON for your own scripts or an AI agent, with a 3-day grace period
python -m isp_line_guard audit --subscribers subscribers.csv --payments payments.csv \
  --grace-days 3 --json
```

### Input format

`subscribers.csv` — one row per line:

```csv
subscriber_id,name,phone,package,monthly_fee,expiry_date,status,collector,reseller,connection_date,device_count,allowed_devices,commission_pct
S001,Rahim Uddin,01711000001,20 Mbps,800,2027-01-31,active,Karim,Area-A,2026-06-01,1,1,10
```

`status` is `active`, `suspended`, or `disconnected`. `device_count`, `allowed_devices`, and `commission_pct` are optional.

`payments.csv` — one row per payment; `period` is `YYYY-MM` (inferred from `date` when omitted), `method` is `cash`, `bkash`, `nagad`, or your own label:

```csv
payment_id,subscriber_id,amount,date,method,collector,trx_id,period
P001,S001,800,2027-01-01,cash,Karim,,2027-01
```

`handovers.csv` (optional) — cash each collector physically handed to the office this period:

```csv
collector,date,amount
Karim,2027-01-01,800
```

## Agentic Prompts & Automation

The [`prompts/`](prompts/) directory ships ready-to-use material for AI assistants:

- [`prompts/system_agent.md`](prompts/system_agent.md) — a system prompt for an ISP operations agent that works only from your exports, restores wrong cutoffs first, never credits a TrxID twice, keeps phones masked, and never disconnects anyone on its own.
- [`prompts/automation_workflow.md`](prompts/automation_workflow.md) — a daily end-of-day audit workflow using `--strict`, with a weekly collection-rate and reseller-settlement review.

## Honest Limitations

- This is an **audit**, not a billing platform: no MikroTik/RADIUS control, no payment gateway, no SMS sending, no auto-disconnect.
- Results are only as fresh as your CSV exports. A payment taken after export will look unpaid — always confirm before suspending a line.
- Collector reconciliation covers the current period's cash; keep one handover file per period.
- The shared-line flag is a suspect signal from device counts you supply, not proof of sharing.
- Example data is fictional. Keep real subscriber exports private — reports mask phone numbers, but the source CSVs do not.

## Roadmap

- Multi-period arrears ageing (30/60/90-day due buckets)
- Cable-TV subscriber mode with the same collector reconciliation
- Optional MikroTik PPPoE secret export cross-check (read-only)
- Per-package and per-area collection-rate trends across saved JSON reports

## Contributing

Issues and pull requests are welcome. Add a test for every new audit rule, keep the tool offline and dependency-free, and use fictional data only — never real subscriber names, phone numbers, or transaction ids. Run `python -m pytest -q` before submitting.

## License

MIT — Copyright (c) 2026 Abu Samet Ibna Haque. See [LICENSE](LICENSE).
