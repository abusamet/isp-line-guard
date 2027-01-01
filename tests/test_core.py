# SPDX-License-Identifier: MIT
from datetime import date
from decimal import Decimal

from isp_line_guard.cli import main
from isp_line_guard.core import (audit, mask_phone, normalize_phone,
                                 parse_handovers, parse_payments,
                                 parse_subscribers, read_csv_text, render_csv,
                                 render_text, valid_bd_phone)

TODAY = date(2027, 1, 1)
SUBS = """subscriber_id,name,phone,package,monthly_fee,expiry_date,status,collector,reseller,connection_date,device_count,allowed_devices,commission_pct
S001,Rahim,01711000001,20 Mbps,800,2027-01-31,active,Karim,Area-A,2026-06-01,1,1,10
S002,Fatema,01811000002,10 Mbps,600,2026-12-20,active,Karim,Area-A,2026-03-01,1,1,10
S003,Arif,+8801911000003,20 Mbps,800,2027-01-31,suspended,Karim,Area-A,2026-08-01,1,1,10
"""
PAYS = """payment_id,subscriber_id,amount,date,method,collector,trx_id,period
P001,S001,800,2027-01-01,cash,Karim,,2027-01
P002,S003,800,2027-01-01,bkash,,TXN1,2027-01
"""


def run(subs=SUBS, pays=PAYS, hands="", **kw):
    return audit(parse_subscribers(read_csv_text(subs)),
                 parse_payments(read_csv_text(pays)),
                 parse_handovers(read_csv_text(hands)) if hands else [],
                 today=TODAY, **kw)


def codes(report):
    return {i.code for i in report.issues}


def test_phone_normalize_and_mask():
    assert normalize_phone("+880 1711-000001") == "01711000001"
    assert valid_bd_phone("01711000001")
    assert not valid_bd_phone("01211000001")
    assert mask_phone("01711000001") == "017****001"


def test_expired_but_active_is_critical():
    r = run()
    assert "EXPIRED_BUT_ACTIVE" in codes(r)
    assert r.summary()["revenue_at_risk_expired_active"] == 600


def test_paid_but_suspended_wrong_cutoff():
    r = run()
    assert "PAID_BUT_SUSPENDED" in codes(r)
    assert r.summary()["wrong_cutoff_count"] == 1
    assert [x.verdict for x in r.results if x.subscriber.subscriber_id == "S003"] == ["RESTORE_REVIEW"]


def test_collection_rate_and_due():
    s = run().summary()
    assert s["billed_this_period"] == 2200
    assert s["collected_this_period"] == 1600
    assert s["due_this_period"] == 600
    assert s["collection_rate_pct"] == 72.7


def test_grace_days_suppresses_expired_flag():
    assert "EXPIRED_BUT_ACTIVE" not in codes(run(grace_days=30))


def test_partial_and_overpaid():
    pays = PAYS.replace("P001,S001,800", "P001,S001,300")
    assert "PARTIAL_PAYMENT" in codes(run(pays=pays))
    pays = PAYS.replace("P001,S001,800", "P001,S001,1000")
    assert "OVERPAID" in codes(run(pays=pays))


def test_duplicate_trx_and_unknown_subscriber():
    pays = PAYS + "P003,S999,600,2027-01-01,bkash,,TXN1,2027-01\n"
    found = codes(run(pays=pays))
    assert "DUPLICATE_TRX" in found and "UNKNOWN_SUBSCRIBER_PAYMENT" in found


def test_possible_duplicate_payment():
    pays = PAYS + "P003,S001,800,2027-01-01,cash,Karim,,2027-01\n"
    assert "POSSIBLE_DUPLICATE_PAYMENT" in codes(run(pays=pays))


def test_collector_shortfall_current_period_only():
    hands = "collector,date,amount\nKarim,2027-01-01,500\n"
    r = run(hands=hands)
    assert "COLLECTOR_SHORTFALL" in codes(r)
    assert r.collector_summary[0]["shortfall"] == 300


def test_collector_exact_handover_ok():
    hands = "collector,date,amount\nKarim,2027-01-01,800\n"
    assert "COLLECTOR_SHORTFALL" not in codes(run(hands=hands))


def test_reseller_commission():
    r = run()
    area = r.reseller_summary[0]
    assert area["reseller"] == "Area-A"
    assert area["commission_due"] == 160


def test_never_billed_and_long_unpaid():
    found = codes(run())
    assert "NEVER_BILLED" in found and "LONG_UNPAID" in found


def test_shared_line_and_due_soon():
    subs = SUBS.replace("S001,Rahim,01711000001,20 Mbps,800,2027-01-31",
                        "S001,Rahim,01711000001,20 Mbps,800,2027-01-03").replace(
                        "2026-06-01,1,1,10", "2026-06-01,4,1,10")
    pays = PAYS.replace("P001,S001,800", "P001,S001,100")
    found = codes(run(subs=subs, pays=pays))
    assert "SHARED_LINE_SUSPECT" in found and "DUE_SOON" in found


def test_duplicate_phone_and_invalid_phone():
    subs = SUBS.replace("01811000002", "01711000001").replace("+8801911000003", "12345")
    found = codes(run(subs=subs))
    assert "DUPLICATE_PHONE" in found and "INVALID_PHONE" in found


def test_disconnected_with_credit():
    subs = SUBS + "S004,Old,01311000006,10 Mbps,600,2027-01-31,disconnected,Karim,Area-A,2025-01-01,1,1,10\n"
    assert "DISCONNECTED_WITH_CREDIT" in codes(run(subs=subs))


def test_bangla_digits_and_money_parsing():
    subs = SUBS.replace("800,2027-01-31,active", "৮০০,2027-01-31,active", 1)
    r = run(subs=subs)
    assert r.results[0].subscriber.monthly_fee == Decimal("800")


def test_bn_reminder_and_masked_output():
    r = run()
    text = render_text(r, "bn")
    assert "বকেয়া" in text
    assert "01811000002" not in text
    assert "018****002" in text


def test_csv_and_json_shapes():
    r = run()
    assert render_csv(r).splitlines()[0].startswith("subscriber_id")
    data = r.to_dict()
    assert data["summary"]["subscribers"] == 3
    assert data["subscribers"][1]["verdict"] == "SUSPEND_REVIEW"


def test_cli_strict_exit(tmp_path, capsys):
    subs = tmp_path / "s.csv"; subs.write_text(SUBS)
    pays = tmp_path / "p.csv"; pays.write_text(PAYS)
    code = main(["audit", "--subscribers", str(subs), "--payments", str(pays),
                 "--today", "2027-01-01", "--strict"])
    assert code == 2
    assert "EXPIRED_BUT_ACTIVE" in capsys.readouterr().out


def test_cli_json_and_missing_file(tmp_path, capsys):
    subs = tmp_path / "s.csv"; subs.write_text(SUBS)
    pays = tmp_path / "p.csv"; pays.write_text(PAYS)
    assert main(["audit", "--subscribers", str(subs), "--payments", str(pays),
                 "--today", "2027-01-01", "--json"]) == 0
    assert '"collection_rate_pct": 72.7' in capsys.readouterr().out
    assert main(["audit", "--subscribers", str(tmp_path / "nope.csv"),
                 "--payments", str(pays)]) == 1
