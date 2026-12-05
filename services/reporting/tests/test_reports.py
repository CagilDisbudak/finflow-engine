"""Reports: transactions, statements (opening/closing balances), daily summary, failed payments,
fraud alerts, CSV/PDF export. / Raporlar ve CSV/PDF dışa aktarma."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from finflow_common.events.schemas import Role

from projections.models import DailySummary
from projections.services import refresh_daily_summaries
from reports.exports import cell_text, render_csv, render_pdf
from tests.factories import (
    account_created,
    deliver,
    fraud_checked,
    fraud_reviewed,
    ledger_posted,
    payment_lifecycle,
    payment_requested,
)

pytestmark = pytest.mark.django_db


def read_csv(resp) -> list[list[str]]:
    assert resp["Content-Type"].startswith("text/csv")
    return list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))


@pytest.fixture
def payments():
    now = timezone.now()
    alice, bob = uuid.uuid4(), uuid.uuid4()
    a1, b1 = uuid.uuid4(), uuid.uuid4()
    deliver(account_created(a1, alice))
    deliver(account_created(b1, bob))
    ids = {}
    specs = [
        ("rent", alice, a1, b1, "1200.00", "COMPLETED", now - timedelta(days=3), "Rent December"),
        ("coffee", alice, a1, b1, "4.50", "COMPLETED", now - timedelta(days=1), "=HYPERLINK(\"http://x\")"),
        ("fail", alice, a1, b1, "9999.00", "FAILED", now - timedelta(hours=5), "Too much"),
        ("payback", bob, b1, a1, "20.00", "COMPLETED", now - timedelta(hours=2), "Payback"),
    ]
    for name, who, src, dst, amount, final, start, desc in specs:
        pid = uuid.uuid4()
        ids[name] = pid
        events = payment_lifecycle(pid, initiator=who, src=src, dst=dst, amount=amount, start=start, final=final,
                                   reason_code="INSUFFICIENT_FUNDS")
        events[0] = payment_requested(pid, initiator=who, src=src, dst=dst, amount=amount, requested_at=start,
                                      description=desc)
        for env in events:
            deliver(env)
    stranger = uuid.uuid4()
    for env in payment_lifecycle(uuid.uuid4(), initiator=stranger, src=uuid.uuid4(), dst=uuid.uuid4(),
                                 start=now - timedelta(hours=1)):
        deliver(env)
    return {"alice": alice, "bob": bob, "a1": a1, "b1": b1, **ids}


# --------------------------------------------------------------------------------------------------
# transactions
# --------------------------------------------------------------------------------------------------
def test_transactions_scoped_and_paginated(client_for, payments):
    staff = client_for(Role.AUDITOR).get("/api/v1/reports/transactions?page_size=2").json()
    assert staff["total"] == 5 and staff["page_size"] == 2 and staff["total_pages"] == 3 and len(staff["items"]) == 2
    alice = client_for(Role.CUSTOMER, user_id=payments["alice"]).get("/api/v1/reports/transactions").json()
    assert alice["total"] == 4  # 3 initiated + 1 received
    item = next(i for i in alice["items"] if i["id"] == str(payments["rent"]))
    assert item["amount"] == "1200.00" and isinstance(item["amount"], str)
    assert item["status"] == "COMPLETED" and item["ledger_reference"] == f"PAY-{payments['rent']}"
    assert [i["created_at"] for i in alice["items"]] == sorted((i["created_at"] for i in alice["items"]),
                                                               reverse=True)
    stranger = client_for(Role.CUSTOMER).get("/api/v1/reports/transactions").json()
    assert stranger["total"] == 0


def test_transactions_filters(client_for, payments):
    c = client_for(Role.OPERATOR)

    def total(query: str) -> int:
        resp = c.get(f"/api/v1/reports/transactions?{query}")
        assert resp.status_code == 200, resp.content
        return resp.json()["total"]

    assert total("status=FAILED") == 1
    assert total("status=FAILED,COMPLETED") == 5
    assert total("payment_type=TRANSFER") == 5
    assert total(f"account_id={payments['b1']}") == 4
    assert total(f"customer_id={payments['bob']}") == 4
    assert total(f"initiator_id={payments['bob']}") == 1
    assert total("search=december") == 1
    assert total(f"search={payments['coffee']}") == 1
    assert total(f"search={str(payments['coffee'])[:8]}") == 1
    assert total("min_amount=100.01&max_amount=1500") == 1
    assert total("currency=usd") == 5
    day = (timezone.now() - timedelta(days=2)).date().isoformat()
    assert total(f"date_from={day}") == 4
    assert total(f"date_to={day}") == 1
    assert total(f"date_to={timezone.now().date().isoformat()}") == 5  # date-only date_to is inclusive
    assert total("failure_code=INSUFFICIENT_FUNDS") == 1
    ordered = c.get("/api/v1/reports/transactions?ordering=amount").json()["items"]
    assert [i["amount"] for i in ordered][:2] == ["4.50", "20.00"]
    assert c.get("/api/v1/reports/transactions?status=BOGUS").status_code == 400
    assert c.get("/api/v1/reports/transactions?date_from=yesterday").status_code == 400
    assert c.get("/api/v1/reports/transactions?format=xml").status_code == 400


def test_transactions_csv_export(client_for, payments):
    resp = client_for(Role.CUSTOMER, user_id=payments["alice"]).get("/api/v1/reports/transactions?format=csv")
    assert resp.status_code == 200
    assert resp["Content-Disposition"].startswith('attachment; filename="transactions-')
    rows = read_csv(resp)
    assert rows[0][0] == "Payment ID / Ödeme No" and "Amount / Tutar" in rows[0]
    assert len(rows) == 1 + 4
    amount_col = rows[0].index("Amount / Tutar")
    assert {r[amount_col] for r in rows[1:]} == {"1200.00", "4.50", "9999.00", "20.00"}
    desc_col = rows[0].index("Description / Açıklama")
    assert '\'=HYPERLINK("http://x")' in [r[desc_col] for r in rows[1:]]  # formula injection neutralised


def test_transactions_pdf_export_and_truncation(client_for, payments, settings):
    resp = client_for(Role.ADMIN).get("/api/v1/reports/transactions?format=pdf")
    assert resp.status_code == 200 and resp["Content-Type"] == "application/pdf"
    assert resp.content.startswith(b"%PDF")
    assert "X-Report-Truncated" not in resp
    settings.REPORT_EXPORT_MAX_ROWS = 2
    resp = client_for(Role.ADMIN).get("/api/v1/reports/transactions?format=csv")
    assert resp["X-Report-Truncated"] == "true" and len(read_csv(resp)) == 3


# --------------------------------------------------------------------------------------------------
# statements
# --------------------------------------------------------------------------------------------------
D = lambda s: datetime.fromisoformat(s).replace(tzinfo=UTC)  # noqa: E731


@pytest.fixture
def statement_account():
    alice, acc = uuid.uuid4(), uuid.uuid4()
    deliver(account_created(acc, alice, created_at=D("2026-10-01T00:00:00")))
    transfer = uuid.uuid4()
    deliver(payment_requested(transfer, initiator=alice, src=acc, dst=uuid.uuid4(), amount="200.00",
                              requested_at=D("2026-11-10T09:00:00"), description="Rent November"))
    postings = [
        (uuid.uuid4(), "CREDIT", "1000.00", "1000.00", "2026-11-01T10:00:00", "DEPOSIT"),
        (transfer, "DEBIT", "200.00", "800.00", "2026-11-10T09:00:01", "TRANSFER"),
        (uuid.uuid4(), "CREDIT", "50.00", "850.00", "2026-11-20T12:00:00", "TRANSFER"),
        (uuid.uuid4(), "DEBIT", "25.00", "825.00", "2026-12-02T08:00:00", "WITHDRAWAL"),
    ]
    for pid, direction, amount, after, posted, entry_type in postings:
        other = "SYSTEM:CASH:USD" if entry_type in ("DEPOSIT", "WITHDRAWAL") else str(uuid.uuid4())
        lines = [{"account_ref": acc, "direction": direction, "amount": amount, "balance_after": after,
                  "customer_id": alice},
                 {"account_ref": other, "direction": "DEBIT" if direction == "CREDIT" else "CREDIT",
                  "amount": amount}]
        deliver(ledger_posted(pid, lines, entry_type=entry_type, posted_at=D(posted)))
    return {"alice": alice, "account": acc}


STATEMENT_Q = "date_from=2026-11-05&date_to=2026-11-30"


def test_statement_opening_closing_balances(client_for, statement_account):
    c = client_for(Role.CUSTOMER, user_id=statement_account["alice"])
    resp = c.get(f"/api/v1/reports/statements?account_id={statement_account['account']}&{STATEMENT_Q}")
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["currency"] == "USD"
    assert body["opening_balance"] == "1000.00" and body["closing_balance"] == "850.00"
    assert body["total_debits"] == "200.00" and body["total_credits"] == "50.00"
    assert [(line["direction"], line["amount"], line["balance_after"]) for line in body["lines"]] == [
        ("DEBIT", "200.00", "800.00"), ("CREDIT", "50.00", "850.00")]
    assert body["lines"][0]["description"] == "Rent November"
    assert body["lines"][1]["description"].startswith("Transfer PAY-")


def test_statement_without_balance_after_is_computed(client_for):
    alice, acc = uuid.uuid4(), uuid.uuid4()
    deliver(account_created(acc, alice))
    for direction, amount, posted in (("CREDIT", "500.00", "2026-11-01T00:00:00"),
                                      ("DEBIT", "120.00", "2026-11-03T00:00:00"),
                                      ("CREDIT", "30.00", "2026-11-15T00:00:00")):
        deliver(ledger_posted(uuid.uuid4(), [{"account_ref": acc, "direction": direction, "amount": amount},
                                             {"account_ref": "SYSTEM:CASH:USD", "direction": "DEBIT",
                                              "amount": amount}], posted_at=D(posted)))
    body = client_for(Role.OPERATOR).get(
        f"/api/v1/reports/statements?account_id={acc}&date_from=2026-11-02&date_to=2026-11-30").json()
    assert body["opening_balance"] == "500.00" and body["closing_balance"] == "410.00"
    assert [line["balance_after"] for line in body["lines"]] == ["380.00", "410.00"]


def test_statement_empty_period_and_defaults(client_for, statement_account):
    c = client_for(Role.AUDITOR)
    acc = statement_account["account"]
    body = c.get(f"/api/v1/reports/statements?account_id={acc}&date_from=2026-12-03&date_to=2026-12-04").json()
    assert body["opening_balance"] == body["closing_balance"] == "825.00" and body["lines"] == []
    assert c.get(f"/api/v1/reports/statements?account_id={acc}").status_code == 200  # default: last 30 days


def test_statement_authorization_and_validation(client_for, statement_account):
    acc = statement_account["account"]
    url = f"/api/v1/reports/statements?account_id={acc}&{STATEMENT_Q}"
    other = client_for(Role.CUSTOMER).get(url)
    assert other.status_code == 404 and other.json()["error"]["code"] == "NOT_FOUND"
    for role in (Role.OPERATOR, Role.FRAUD_ANALYST, Role.AUDITOR, Role.ADMIN):
        assert client_for(role).get(url).status_code == 200
    staff = client_for(Role.ADMIN)
    assert staff.get(f"/api/v1/reports/statements?account_id={uuid.uuid4()}").status_code == 404
    assert staff.get("/api/v1/reports/statements").status_code == 400
    assert staff.get("/api/v1/reports/statements?account_id=nope").status_code == 400
    assert staff.get(f"/api/v1/reports/statements?account_id={acc}&date_from=2026-12-01&date_to=2026-11-01") \
        .status_code == 400


def test_statement_csv_and_pdf(client_for, statement_account):
    c = client_for(Role.CUSTOMER, user_id=statement_account["alice"])
    base = f"/api/v1/reports/statements?account_id={statement_account['account']}&{STATEMENT_Q}"
    rows = read_csv(c.get(base + "&format=csv"))
    assert rows[0] == ["Posted / Kayıt Tarihi", "Reference / Referans", "Description / Açıklama", "Direction / Yön",
                       "Amount / Tutar", "Balance / Bakiye"]
    assert [r[-1] for r in rows[1:]] == ["800.00", "850.00"]
    pdf = c.get(base + "&format=pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


# --------------------------------------------------------------------------------------------------
# daily summary / failed payments / fraud alerts
# --------------------------------------------------------------------------------------------------
def test_daily_summary_refresh_and_report(client_for, payments):
    assert refresh_daily_summaries() > 0
    rows = {(r.date, r.currency): r for r in DailySummary.objects.all()}
    total = sum(r.payment_count for r in rows.values())
    assert total == 5
    assert sum(r.failed_count for r in rows.values()) == 1
    assert sum((r.volume for r in rows.values()), Decimal("0")) == Decimal("1224.50") + Decimal("100.00")
    resp = client_for(Role.ADMIN).get("/api/v1/reports/daily-summary").json()
    assert resp["total"] == len(rows)
    first = resp["items"][0]
    assert set(first) >= {"date", "currency", "payment_count", "completed_count", "failed_count", "volume",
                          "avg_latency_ms"}
    assert isinstance(first["volume"], str)
    today = timezone.now().date().isoformat()
    assert client_for(Role.ADMIN).get(f"/api/v1/reports/daily-summary?date_from={today}&date_to={today}") \
        .json()["total"] <= 1
    rows_csv = read_csv(client_for(Role.ADMIN).get("/api/v1/reports/daily-summary?format=csv"))
    assert rows_csv[0][0] == "Date / Tarih" and "Volume / Hacim" in rows_csv[0]
    pdf = client_for(Role.AUDITOR).get("/api/v1/reports/daily-summary?format=pdf")
    assert pdf.content.startswith(b"%PDF")
    assert client_for(Role.CUSTOMER).get("/api/v1/reports/daily-summary").status_code == 403


def test_daily_summary_incremental_refresh_replaces_window(payments):
    refresh_daily_summaries(full=True)
    before = DailySummary.objects.count()
    assert refresh_daily_summaries(days=1) <= before
    assert DailySummary.objects.count() == before


def test_daily_summary_celery_task(payments):
    from reports.tasks import refresh_daily_summaries as task

    assert task.delay().get() >= 1


def test_failed_payments_report(client_for, payments):
    body = client_for(Role.OPERATOR).get("/api/v1/reports/failed-payments").json()
    assert body["total"] == 1
    [item] = body["items"]
    assert item["failure_code"] == "INSUFFICIENT_FUNDS" and item["failure_reason"]
    rows = read_csv(client_for(Role.OPERATOR).get("/api/v1/reports/failed-payments?format=csv"))
    assert "Reason Code / Neden Kodu" in rows[0] and len(rows) == 2
    assert client_for(Role.CUSTOMER).get("/api/v1/reports/failed-payments").status_code == 403


def test_fraud_alerts_report(client_for, payments):
    alert = uuid.uuid4()
    deliver(fraud_checked(payments["rent"], risk_level="HIGH", decision="REVIEW", score=72, alert_id=alert,
                          rules=["LARGE_AMOUNT"]))
    deliver(fraud_checked(payments["fail"], risk_level="CRITICAL", decision="REJECT", score=95,
                          alert_id=uuid.uuid4()))
    deliver(fraud_checked(payments["coffee"], risk_level="LOW", decision="APPROVE", score=5))
    c = client_for(Role.FRAUD_ANALYST)
    body = c.get("/api/v1/reports/fraud-alerts").json()
    assert body["total"] == 2
    rent = next(i for i in body["items"] if i["payment_id"] == str(payments["rent"]))
    assert rent["status"] == "OPEN" and rent["amount"] == "1200.00" and rent["currency"] == "USD"
    assert rent["customer_id"] == str(payments["alice"]) and rent["rule_names"] == ["LARGE_AMOUNT"]
    assert c.get("/api/v1/reports/fraud-alerts?status=AUTO_REJECTED").json()["total"] == 1
    assert c.get("/api/v1/reports/fraud-alerts?risk_level=HIGH,CRITICAL&min_score=90").json()["total"] == 1
    assert c.get("/api/v1/reports/fraud-alerts?search=LARGE_AMOUNT").json()["total"] == 1
    assert c.get(f"/api/v1/reports/fraud-alerts?search={alert}").json()["total"] == 1
    deliver(fraud_reviewed(payments["rent"], alert, decision="APPROVE"))
    assert c.get("/api/v1/reports/fraud-alerts?status=APPROVED").json()["total"] == 1
    assert c.get("/api/v1/reports/fraud-alerts?status=OPEN").json()["total"] == 0
    assert c.get("/api/v1/reports/fraud-alerts?status=WHATEVER").status_code == 400
    rows = read_csv(c.get("/api/v1/reports/fraud-alerts?format=csv"))
    assert "Risk Level / Risk Seviyesi" in rows[0] and len(rows) == 3
    assert c.get("/api/v1/reports/fraud-alerts?format=pdf").content.startswith(b"%PDF")
    for role in (Role.OPERATOR, Role.AUDITOR, Role.ADMIN):
        assert client_for(role).get("/api/v1/reports/fraud-alerts").status_code == 200
    assert client_for(Role.CUSTOMER).get("/api/v1/reports/fraud-alerts").status_code == 403


# --------------------------------------------------------------------------------------------------
# export helpers
# --------------------------------------------------------------------------------------------------
def test_cell_text_formats():
    assert cell_text(Decimal("5")) == "5.00" and cell_text(Decimal("1.2345")) == "1.2345"
    assert cell_text(datetime(2026, 12, 5, 13, 0, tzinfo=UTC)) == "2026-12-05 13:00:00 UTC"
    assert cell_text(None) == "" and cell_text(True) == "true"
    assert cell_text(["a", "b"]) == "a, b" and cell_text({"k": 1}) == "k=1"
    assert cell_text(datetime(2026, 12, 5).date()) == "2026-12-05"


def test_render_helpers_with_turkish_text_and_empty_table():
    from reports.exports import Column

    cols = [Column("name", "Name", "Ad"), Column("amount", "Amount", "Tutar", numeric=True)]
    rows = [{"name": "Şükrü Ağaoğlu – İğdır", "amount": Decimal("-12.00")}]
    data = render_csv(cols, rows).decode("utf-8-sig")
    assert "Şükrü Ağaoğlu – İğdır" in data and "-12.00" in data  # negative numbers not escaped
    pdf = render_pdf(title="Test / Deneme", period="2026", columns=cols, rows=rows, summary=[("Toplam", "1")])
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000
    assert render_pdf(title="Empty / Boş", period="-", columns=cols, rows=[]).startswith(b"%PDF")
