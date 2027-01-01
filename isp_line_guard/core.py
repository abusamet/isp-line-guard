# SPDX-License-Identifier: MIT
"""Offline audit for local ISP / cable-internet subscriber billing.

The auditor never touches a router, RADIUS server, or payment gateway. It
reads the operator's own CSV exports and flags the leaks that manual
notebooks hide: expired lines still active, paid lines wrongly suspended,
partial and duplicate payments, collector cash shortfalls, reseller dues,
never-billed new connections, and lines shared beyond the allowed devices.
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Dict, Iterable, List, Optional, Sequence

BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
VALID_STATUSES = {"active", "suspended", "disconnected"}
CASH_METHODS = {"cash", "hand", "collector"}


def _clean(value: object) -> str:
    return str(value or "").strip().translate(BANGLA_DIGITS)


def parse_money(value: object) -> Decimal:
    text = _clean(value).replace(",", "").replace("Tk", "").replace("৳", "").strip()
    if not text:
        return Decimal("0")
    try:
        return Decimal(text)
    except InvalidOperation:
        return Decimal("0")


def parse_int(value: object, default: int = 0) -> int:
    text = _clean(value)
    try:
        return int(float(text)) if text else default
    except ValueError:
        return default


def parse_date(value: object) -> Optional[date]:
    text = _clean(value)
    if not text:
        return None
    for fmt_len in (10,):
        try:
            return date.fromisoformat(text[:fmt_len])
        except ValueError:
            return None
    return None


def normalize_phone(value: object) -> str:
    digits = re.sub(r"\D", "", _clean(value))
    if digits.startswith("880") and len(digits) == 13:
        digits = "0" + digits[3:]
    return digits


def valid_bd_phone(phone: str) -> bool:
    return bool(re.fullmatch(r"01[3-9]\d{8}", phone))


def mask_phone(phone: str) -> str:
    if len(phone) >= 7:
        return phone[:3] + "****" + phone[-3:]
    return "****" if phone else ""


@dataclass
class Subscriber:
    subscriber_id: str
    name: str
    phone: str
    package: str
    monthly_fee: Decimal
    expiry_date: Optional[date]
    status: str
    collector: str = ""
    reseller: str = ""
    connection_date: Optional[date] = None
    device_count: int = 0
    allowed_devices: int = 1
    commission_pct: Decimal = Decimal("0")


@dataclass
class Payment:
    payment_id: str
    subscriber_id: str
    amount: Decimal
    paid_on: Optional[date]
    method: str = ""
    collector: str = ""
    trx_id: str = ""
    period: str = ""


@dataclass
class Handover:
    collector: str
    handed_on: Optional[date]
    amount: Decimal


@dataclass
class Issue:
    code: str
    severity: str  # critical | warning | info
    subject: str
    detail: str

    def to_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity,
                "subject": self.subject, "detail": self.detail}


@dataclass
class SubscriberResult:
    subscriber: Subscriber
    paid_this_period: Decimal
    balance: Decimal
    last_payment: Optional[date]
    verdict: str
    flags: List[str] = field(default_factory=list)

    def to_dict(self, lang: str = "en") -> dict:
        s = self.subscriber
        return {
            "subscriber_id": s.subscriber_id, "name": s.name,
            "phone_masked": mask_phone(s.phone), "package": s.package,
            "status": s.status, "collector": s.collector, "reseller": s.reseller,
            "monthly_fee": float(s.monthly_fee),
            "expiry_date": s.expiry_date.isoformat() if s.expiry_date else None,
            "paid_this_period": float(self.paid_this_period),
            "balance": float(self.balance),
            "last_payment": self.last_payment.isoformat() if self.last_payment else None,
            "verdict": self.verdict, "flags": self.flags,
            "reminder": reminder_draft(self, lang) if self.balance > 0 else "",
        }


def read_csv_text(text: str) -> List[dict]:
    reader = csv.DictReader(io.StringIO(text))
    return [{(k or "").strip().lower(): (v or "") for k, v in row.items()}
            for row in reader]


def parse_subscribers(rows: Sequence[dict]) -> List[Subscriber]:
    subs = []
    for row in rows:
        sid = _clean(row.get("subscriber_id") or row.get("id"))
        if not sid:
            continue
        status = _clean(row.get("status") or "active").lower()
        if status not in VALID_STATUSES:
            status = "active"
        subs.append(Subscriber(
            subscriber_id=sid,
            name=_clean(row.get("name")),
            phone=normalize_phone(row.get("phone")),
            package=_clean(row.get("package")),
            monthly_fee=parse_money(row.get("monthly_fee") or row.get("fee")),
            expiry_date=parse_date(row.get("expiry_date") or row.get("expiry")),
            status=status,
            collector=_clean(row.get("collector")),
            reseller=_clean(row.get("reseller")),
            connection_date=parse_date(row.get("connection_date")),
            device_count=parse_int(row.get("device_count")),
            allowed_devices=max(1, parse_int(row.get("allowed_devices"), 1)),
            commission_pct=parse_money(row.get("commission_pct")),
        ))
    return subs


def parse_payments(rows: Sequence[dict]) -> List[Payment]:
    payments = []
    for i, row in enumerate(rows, 1):
        sid = _clean(row.get("subscriber_id") or row.get("id"))
        if not sid:
            continue
        payments.append(Payment(
            payment_id=_clean(row.get("payment_id")) or f"row-{i}",
            subscriber_id=sid,
            amount=parse_money(row.get("amount")),
            paid_on=parse_date(row.get("date") or row.get("paid_on")),
            method=_clean(row.get("method")).lower(),
            collector=_clean(row.get("collector")),
            trx_id=_clean(row.get("trx_id") or row.get("trxid")),
            period=_clean(row.get("period")),
        ))
    return payments


def parse_handovers(rows: Sequence[dict]) -> List[Handover]:
    out = []
    for row in rows:
        collector = _clean(row.get("collector"))
        if collector:
            out.append(Handover(collector, parse_date(row.get("date")),
                                parse_money(row.get("amount") or row.get("handed_amount"))))
    return out


def reminder_draft(result: SubscriberResult, lang: str = "en") -> str:
    s = result.subscriber
    amount = f"{result.balance:.0f}"
    expiry = s.expiry_date.isoformat() if s.expiry_date else "-"
    if lang == "bn":
        return (f"আসসালামু আলাইকুম {s.name}, আপনার ইন্টারনেট লাইনের বকেয়া "
                f"{amount} টাকা। মেয়াদ শেষ: {expiry}। অনুগ্রহ করে পরিশোধ করুন, "
                f"নইলে লাইন সাময়িক বন্ধ হতে পারে। ধন্যবাদ।")
    return (f"Hello {s.name}, your internet line has {amount} taka due. "
            f"Expiry: {expiry}. Please pay soon to avoid temporary suspension. Thank you.")


@dataclass
class Report:
    today: date
    results: List[SubscriberResult]
    issues: List[Issue]
    collector_summary: List[dict]
    reseller_summary: List[dict]

    @property
    def critical_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "critical")

    def summary(self) -> dict:
        billed = sum((r.subscriber.monthly_fee for r in self.results
                      if r.subscriber.status != "disconnected"), Decimal("0"))
        collected = sum((r.paid_this_period for r in self.results), Decimal("0"))
        due = sum((r.balance for r in self.results if r.balance > 0), Decimal("0"))
        at_risk = sum((r.balance for r in self.results
                       if "EXPIRED_BUT_ACTIVE" in r.flags and r.balance > 0), Decimal("0"))
        return {
            "today": self.today.isoformat(),
            "subscribers": len(self.results),
            "active": sum(1 for r in self.results if r.subscriber.status == "active"),
            "suspended": sum(1 for r in self.results if r.subscriber.status == "suspended"),
            "disconnected": sum(1 for r in self.results if r.subscriber.status == "disconnected"),
            "billed_this_period": float(billed),
            "collected_this_period": float(collected),
            "due_this_period": float(due),
            "collection_rate_pct": round(float(collected / billed * 100), 1) if billed else 0.0,
            "revenue_at_risk_expired_active": float(at_risk),
            "wrong_cutoff_count": sum(1 for r in self.results if "PAID_BUT_SUSPENDED" in r.flags),
            "issues_by_severity": dict(Counter(i.severity for i in self.issues)),
            "issues_by_code": dict(Counter(i.code for i in self.issues)),
            "verdicts": dict(Counter(r.verdict for r in self.results)),
        }

    def to_dict(self, lang: str = "en") -> dict:
        return {
            "summary": self.summary(),
            "subscribers": [r.to_dict(lang) for r in self.results],
            "issues": [i.to_dict() for i in self.issues],
            "collectors": self.collector_summary,
            "resellers": self.reseller_summary,
        }


def audit(subscribers: Sequence[Subscriber], payments: Sequence[Payment],
          handovers: Sequence[Handover] = (), today: Optional[date] = None,
          grace_days: int = 0, due_soon_days: int = 3,
          long_unpaid_days: int = 60) -> Report:
    today = today or date.today()
    period = today.strftime("%Y-%m")
    issues: List[Issue] = []
    by_id: Dict[str, Subscriber] = {}
    for s in subscribers:
        if s.subscriber_id in by_id:
            issues.append(Issue("DUPLICATE_SUBSCRIBER_ID", "critical", s.subscriber_id,
                                "Subscriber id appears more than once; billing may double-count."))
        by_id.setdefault(s.subscriber_id, s)

    phone_owners: Dict[str, List[str]] = defaultdict(list)
    for s in subscribers:
        if s.phone:
            phone_owners[s.phone].append(s.subscriber_id)
    dup_phones = {p: ids for p, ids in phone_owners.items() if len(ids) > 1}

    paid_by_sub: Dict[str, List[Payment]] = defaultdict(list)
    trx_seen: Dict[str, List[Payment]] = defaultdict(list)
    for p in payments:
        paid_by_sub[p.subscriber_id].append(p)
        if p.trx_id:
            trx_seen[p.trx_id].append(p)
        if p.subscriber_id not in by_id:
            issues.append(Issue("UNKNOWN_SUBSCRIBER_PAYMENT", "critical", p.payment_id,
                                f"Payment {p.amount:.0f} taka names unknown subscriber {p.subscriber_id}."))
        if p.paid_on and p.paid_on > today:
            issues.append(Issue("FUTURE_PAYMENT", "warning", p.payment_id,
                                f"Payment dated {p.paid_on.isoformat()}, after today."))
        sub = by_id.get(p.subscriber_id)
        if sub and sub.status == "disconnected":
            issues.append(Issue("PAYMENT_FOR_DISCONNECTED", "warning", p.payment_id,
                                f"Payment recorded for disconnected subscriber {p.subscriber_id}."))
    for trx, group in trx_seen.items():
        if len(group) > 1:
            issues.append(Issue("DUPLICATE_TRX", "critical", trx,
                                f"Transaction id used {len(group)} times; never credit it twice."))
    seen_payment: Dict[tuple, Payment] = {}
    for p in payments:
        key = (p.subscriber_id, str(p.amount), p.paid_on.isoformat() if p.paid_on else "")
        if key in seen_payment and not (p.trx_id and p.trx_id == seen_payment[key].trx_id):
            issues.append(Issue("POSSIBLE_DUPLICATE_PAYMENT", "warning", p.payment_id,
                                "Same subscriber, amount and date as an earlier payment; verify before crediting."))
        seen_payment.setdefault(key, p)

    results: List[SubscriberResult] = []
    for s in subscribers:
        own = paid_by_sub.get(s.subscriber_id, [])
        paid_period = sum((p.amount for p in own
                           if (p.period or (p.paid_on.strftime("%Y-%m") if p.paid_on else "")) == period),
                          Decimal("0"))
        balance = s.monthly_fee - paid_period if s.status != "disconnected" else -paid_period
        last = max((p.paid_on for p in own if p.paid_on), default=None)
        flags: List[str] = []

        def flag(code: str, severity: str, detail: str) -> None:
            flags.append(code)
            issues.append(Issue(code, severity, s.subscriber_id, detail))

        if not s.phone:
            flag("MISSING_PHONE", "warning", "No phone number; reminders cannot reach this subscriber.")
        elif not valid_bd_phone(s.phone):
            flag("INVALID_PHONE", "warning", f"Phone {mask_phone(s.phone)} is not a valid BD mobile number.")
        if s.phone in dup_phones:
            flag("DUPLICATE_PHONE", "warning",
                 f"Phone shared by subscribers {', '.join(dup_phones[s.phone])}; check for duplicate lines.")
        if s.monthly_fee <= 0 and s.status != "disconnected":
            flag("MISSING_FEE", "warning", "Monthly fee is zero or missing; this line bills nothing.")
        if s.expiry_date is None and s.status != "disconnected":
            flag("MISSING_EXPIRY", "warning", "No expiry date; cutoff cannot be automated or audited.")
        expired = bool(s.expiry_date and s.expiry_date < today - timedelta(days=grace_days))
        if s.status == "active" and expired:
            flag("EXPIRED_BUT_ACTIVE", "critical",
                 f"Line expired {s.expiry_date} but is still active; revenue is leaking.")
        if (s.status == "active" and s.expiry_date and not expired
                and s.expiry_date <= today + timedelta(days=due_soon_days) and balance > 0):
            flag("DUE_SOON", "warning", f"Expires {s.expiry_date} with {balance:.0f} taka due.")
        if s.status == "suspended" and balance <= 0 and not expired:
            flag("PAID_BUT_SUSPENDED", "critical",
                 "Subscriber has paid and is in date but the line is suspended; restore it.")
        if s.status == "disconnected" and (paid_period > 0 or (s.expiry_date and s.expiry_date > today)):
            flag("DISCONNECTED_WITH_CREDIT", "warning",
                 "Disconnected line still has paid time or a payment this period; refund or reactivate.")
        if Decimal("0") < paid_period < s.monthly_fee:
            flag("PARTIAL_PAYMENT", "warning",
                 f"Paid {paid_period:.0f} of {s.monthly_fee:.0f} taka this period.")
        if paid_period > s.monthly_fee > 0:
            flag("OVERPAID", "info", f"Overpaid by {paid_period - s.monthly_fee:.0f} taka; carry the credit forward.")
        if not own and s.connection_date and s.connection_date <= today - timedelta(days=30) \
                and s.status != "disconnected":
            flag("NEVER_BILLED", "critical",
                 f"Connected {s.connection_date} with no payment ever recorded.")
        if s.status == "active" and balance > 0:
            reference = last or s.connection_date
            if reference and reference <= today - timedelta(days=long_unpaid_days):
                flag("LONG_UNPAID", "critical",
                     f"No payment since {reference}; silent churn or a dead line still billed.")
        if s.device_count > s.allowed_devices:
            flag("SHARED_LINE_SUSPECT", "warning",
                 f"{s.device_count} devices on a line allowing {s.allowed_devices}; check for sharing.")

        if "PAID_BUT_SUSPENDED" in flags:
            verdict = "RESTORE_REVIEW"
        elif "EXPIRED_BUT_ACTIVE" in flags:
            verdict = "SUSPEND_REVIEW"
        elif "NEVER_BILLED" in flags or "LONG_UNPAID" in flags:
            verdict = "INVESTIGATE"
        elif balance > 0 and s.status != "disconnected":
            verdict = "COLLECT"
        elif flags:
            verdict = "REVIEW"
        else:
            verdict = "OK"
        results.append(SubscriberResult(s, paid_period, balance, last, verdict, flags))

    # Collector cash: only cash handed to a collector must be handed over.
    collected_cash: Dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    for p in payments:
        if (p.period or (p.paid_on.strftime("%Y-%m") if p.paid_on else "")) != period:
            continue
        collector = p.collector or (by_id[p.subscriber_id].collector if p.subscriber_id in by_id else "")
        if collector and (p.method in CASH_METHODS or not p.method):
            collected_cash[collector] += p.amount
    handed: Dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    for h in handovers:
        handed[h.collector] += h.amount
    collector_summary = []
    for collector in sorted(set(collected_cash) | set(handed)):
        shortfall = collected_cash[collector] - handed[collector] if handovers else Decimal("0")
        collector_summary.append({
            "collector": collector,
            "cash_collected": float(collected_cash[collector]),
            "cash_handed_over": float(handed[collector]) if handovers else None,
            "shortfall": float(shortfall) if handovers else None,
        })
        if handovers and shortfall > 0:
            issues.append(Issue("COLLECTOR_SHORTFALL", "critical", collector,
                                f"Collected {collected_cash[collector]:.0f} taka cash but handed over "
                                f"{handed[collector]:.0f}; shortfall {shortfall:.0f} taka."))
        elif handovers and shortfall < 0:
            issues.append(Issue("COLLECTOR_EXCESS", "warning", collector,
                                f"Handed over {-shortfall:.0f} taka more than recorded cash collections."))

    reseller_map: Dict[str, dict] = {}
    for r in results:
        name = r.subscriber.reseller or "(direct)"
        entry = reseller_map.setdefault(name, {"reseller": name, "subscribers": 0,
                                               "billed": Decimal("0"), "collected": Decimal("0"),
                                               "due": Decimal("0"), "commission_due": Decimal("0")})
        entry["subscribers"] += 1
        if r.subscriber.status != "disconnected":
            entry["billed"] += r.subscriber.monthly_fee
        entry["collected"] += r.paid_this_period
        if r.balance > 0:
            entry["due"] += r.balance
        entry["commission_due"] += r.paid_this_period * r.subscriber.commission_pct / Decimal("100")
    reseller_summary = []
    for entry in sorted(reseller_map.values(), key=lambda e: e["reseller"]):
        billed = entry["billed"]
        reseller_summary.append({
            "reseller": entry["reseller"], "subscribers": entry["subscribers"],
            "billed": float(billed), "collected": float(entry["collected"]),
            "due": float(entry["due"]), "commission_due": float(entry["commission_due"]),
            "collection_rate_pct": round(float(entry["collected"] / billed * 100), 1) if billed else 0.0,
        })

    order = {"critical": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda i: (order[i.severity], i.code, i.subject))
    return Report(today, results, issues, collector_summary, reseller_summary)


def render_text(report: Report, lang: str = "en") -> str:
    s = report.summary()
    lines = [
        f"ISP line guard — audit for {s['today']}",
        f"Subscribers: {s['subscribers']} (active {s['active']}, suspended {s['suspended']}, "
        f"disconnected {s['disconnected']})",
        f"Billed {s['billed_this_period']:.0f} taka | collected {s['collected_this_period']:.0f} | "
        f"due {s['due_this_period']:.0f} | collection rate {s['collection_rate_pct']}%",
        f"Revenue at risk (expired but active): {s['revenue_at_risk_expired_active']:.0f} taka | "
        f"wrong cutoffs: {s['wrong_cutoff_count']}",
        "",
        "Subscribers needing action:",
    ]
    acted = False
    for r in report.results:
        if r.verdict != "OK":
            acted = True
            lines.append(f"- {r.subscriber.subscriber_id} {r.subscriber.name} "
                         f"[{mask_phone(r.subscriber.phone)}] {r.verdict} "
                         f"balance {r.balance:.0f} taka flags: {', '.join(r.flags) or '-'}")
            if r.balance > 0 and r.subscriber.status != "disconnected":
                lines.append(f"  reminder: {reminder_draft(r, lang)}")
    if not acted:
        lines.append("- none")
    lines += ["", "Issues:"]
    if report.issues:
        lines += [f"- [{i.severity}] {i.code} {i.subject}: {i.detail}" for i in report.issues]
    else:
        lines.append("- none")
    if report.collector_summary:
        lines += ["", "Collectors:"]
        for c in report.collector_summary:
            lines.append(f"- {c['collector']}: cash collected {c['cash_collected']:.0f} taka"
                         + (f", handed over {c['cash_handed_over']:.0f}, shortfall {c['shortfall']:.0f}"
                            if c["shortfall"] is not None else ""))
    lines += ["", "Resellers:"]
    for r in report.reseller_summary:
        lines.append(f"- {r['reseller']}: {r['subscribers']} subscribers, billed {r['billed']:.0f}, "
                     f"collected {r['collected']:.0f} ({r['collection_rate_pct']}%), due {r['due']:.0f}, "
                     f"commission due {r['commission_due']:.0f} taka")
    return "\n".join(lines) + "\n"


def render_csv(report: Report) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["subscriber_id", "name", "phone_masked", "package", "status",
                     "collector", "reseller", "monthly_fee", "paid_this_period",
                     "balance", "expiry_date", "verdict", "flags"])
    for r in report.results:
        d = r.to_dict()
        writer.writerow([d["subscriber_id"], d["name"], d["phone_masked"], d["package"],
                         d["status"], d["collector"], d["reseller"], d["monthly_fee"],
                         d["paid_this_period"], d["balance"], d["expiry_date"] or "",
                         d["verdict"], ";".join(d["flags"])])
    return buf.getvalue()
