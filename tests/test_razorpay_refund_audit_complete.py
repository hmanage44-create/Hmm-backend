import os
import sys
import json
from decimal import Decimal
from datetime import date, datetime, timedelta, timezone
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

os.environ["TESTING"] = "1"
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-with-at-least-32-characters-long")
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["RAZORPAY_KEY_ID"] = "rzp_test_stayflow2026mock"
os.environ["RAZORPAY_KEY_SECRET"] = "stayflow_rzp_test_secret_mock_2026"
os.environ["RAZORPAY_WEBHOOK_SECRET"] = "stayflow_rzp_whsec_mock_2026"
os.environ["RAZORPAY_MODE"] = "test"

from app.main import app
from app.database.connection import Base, get_db
from app.core.config import settings
from app.core.security import hash_password
from app.models import (
    Tenant, User, RoomType, Room, Guest, Reservation, Payment,
    HotelSettings, Role, RefundTransaction, AuditLog
)
from app.services.razorpay_service import razorpay_service


@pytest.fixture()
def audit_env(monkeypatch):
    settings.JWT_SECRET_KEY = "test-secret-key-with-at-least-32-characters-long"
    settings.RAZORPAY_KEY_ID = "rzp_test_stayflow2026mock"
    settings.RAZORPAY_KEY_SECRET = "stayflow_rzp_test_secret_mock_2026"
    settings.RAZORPAY_WEBHOOK_SECRET = "stayflow_rzp_whsec_mock_2026"
    settings.RAZORPAY_MODE = "test"

    test_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr("app.database.connection.SessionLocal", TestingSession)
    monkeypatch.setattr("app.database.connection.engine", test_engine)
    monkeypatch.setattr("app.main.engine", test_engine)
    monkeypatch.setattr("app.main.init_db_with_retry", lambda *args, **kwargs: None)
    Base.metadata.create_all(bind=test_engine)

    with TestingSession() as db:
        t1 = Tenant(id=1, name="Grand Meridian Chennai", slug="grand-meridian", code="HOTEL-001", is_active=True, status="Active")
        t2 = Tenant(id=2, name="Royal Palace New Delhi", slug="royal-palace", code="HOTEL-002", is_active=True, status="Active")
        db.add_all([t1, t2])
        db.flush()

        db.add_all([
            HotelSettings(id=1, tenant_id=1, hotel_name="Grand Meridian Chennai", gst_percent=Decimal("12.00"), cancellation_hours=24, no_show_charge="First night"),
            HotelSettings(id=2, tenant_id=2, hotel_name="Royal Palace New Delhi", gst_percent=Decimal("12.00"), cancellation_hours=24, no_show_charge="First night"),
        ])

        admin1 = User(email="admin@hotel1.com", full_name="Admin One", password_hash=hash_password("Pass@123"), role="ADMIN", hotel_id=1, tenant_id=1)
        fin1 = User(email="finance@hotel1.com", full_name="Finance One", password_hash=hash_password("Pass@123"), role="FINANCE", hotel_id=1, tenant_id=1)
        admin2 = User(email="admin@hotel2.com", full_name="Admin Two", password_hash=hash_password("Pass@123"), role="ADMIN", hotel_id=2, tenant_id=2)
        db.add_all([admin1, fin1, admin2])

        rt1 = RoomType(id=1, tenant_id=1, name="Standard Room", base_price=Decimal("2000.00"), free_cancellation=True)
        rt2 = RoomType(id=2, tenant_id=2, name="Royal Suite", base_price=Decimal("5000.00"), free_cancellation=True)
        db.add_all([rt1, rt2])
        db.flush()

        rm1 = Room(id=1, tenant_id=1, number="101", floor=1, room_type_id=rt1.id, status="vac")
        rm2 = Room(id=2, tenant_id=2, number="201", floor=2, room_type_id=rt2.id, status="vac")
        db.add_all([rm1, rm2])
        db.flush()

        g1 = Guest(id=1, tenant_id=1, full_name="Vikram Malhotra", email="vikram@example.com", phone="9876543210")
        g2 = Guest(id=2, tenant_id=2, full_name="Ananya Kapoor", email="ananya@example.com", phone="9876500000")
        db.add_all([g1, g2])
        db.flush()

        # Late cancelled booking on Hotel 1 (₹6,720 paid, ₹2,000 fee -> ₹4,720 eligible)
        res1 = Reservation(
            id=1, tenant_id=1, reference="BK-CUST2026-TST", guest_id=g1.id, room_id=rm1.id,
            source="Direct", check_in=date.today(), check_out=date.today() + timedelta(days=3),
            status="Cancelled", total_amount=Decimal("6000.00"),
            cancelled_at=datetime.now(timezone.utc), cancellation_reason="Guest changed travel dates"
        )
        # Cancelled booking on Hotel 2
        res2 = Reservation(
            id=2, tenant_id=2, reference="BK-H2-PEND-01", guest_id=g2.id, room_id=rm2.id,
            source="Direct", check_in=date.today() + timedelta(days=5), check_out=date.today() + timedelta(days=7),
            status="Cancelled", total_amount=Decimal("10000.00"),
            cancelled_at=datetime.now(timezone.utc), cancellation_reason="Schedule change"
        )
        db.add_all([res1, res2])
        db.flush()

        p1 = Payment(
            id=1, tenant_id=1, reservation_id=res1.id, amount=Decimal("6720.00"), method="Razorpay", status="Paid",
            razorpay_order_id="order_live_sim_1", razorpay_payment_id="pay_live_sim_1", transaction_reference="pay_live_sim_1"
        )
        p2 = Payment(
            id=2, tenant_id=2, reservation_id=res2.id, amount=Decimal("11200.00"), method="Razorpay", status="Paid",
            razorpay_order_id="order_live_sim_2", razorpay_payment_id="pay_live_sim_2", transaction_reference="pay_live_sim_2"
        )
        db.add_all([p1, p2])

        db.add(Role(tenant_id=1, name="Finance", code="FINANCE", permissions=json.dumps({
            "/": {"view": True},
            "/finance": {"view": True, "create": True, "edit": True, "approve": True},
            "/bookings": {"view": True, "edit": True, "approve": True},
        })))
        db.commit()

    def override_get_db():
        with TestingSession() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client, TestingSession
    app.dependency_overrides.clear()


def _login(client, email, password="Pass@123"):
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def test_pending_refund_shared_across_booking_and_finance_with_sync_and_webhooks(audit_env, monkeypatch):
    client, _ = audit_env
    fin1_h = {"Authorization": f"Bearer {_login(client, 'finance@hotel1.com')}"}
    adm2_h = {"Authorization": f"Bearer {_login(client, 'admin@hotel2.com')}"}

    # Simulate realistic Razorpay refund API returning initial "pending" status
    def mock_create_refund(razorpay_payment_id, amount_in_paise, notes=None, receipt=None, speed="normal"):
        return {
            "id": f"rfnd_rzp_{razorpay_payment_id[-5:]}",
            "entity": "refund",
            "amount": amount_in_paise,
            "currency": "INR",
            "payment_id": razorpay_payment_id,
            "receipt": receipt,
            "status": "pending",
        }

    monkeypatch.setattr(razorpay_service, "create_refund", mock_create_refund)

    # 1. Initiate partial refund (₹4,720 after ₹2,000 cancellation charge)
    res_rf = client.post(
        "/api/bookings/BK-CUST2026-TST/refund",
        json={"amount": 4720, "refund_type": "PARTIAL", "reason": "Guest changed travel dates", "idempotency_key": "k_pend_1"},
        headers=fin1_h,
    )
    assert res_rf.status_code == 200, res_rf.text
    payload = res_rf.json()
    rf_id = payload["refund"]["refund_id"]
    rzp_rf_id = payload["refund"]["razorpay_refund_id"]
    assert payload["refund"]["refund_status"] == "PENDING"
    assert payload["refund"]["refund_amount"] == 4720.0
    assert payload["summary"]["refund_status"] == "PENDING"
    assert payload["summary"]["refunded_amount"] == 0.0  # Not treated as confirmed refunded while PENDING
    assert payload["summary"]["pending_refund_amount"] == 4720.0
    assert payload["summary"]["remaining_refundable"] == 0.0  # Locked against double refund

    # 2. Duplicate/exceeding refund attempt while PENDING must be blocked cleanly (400/409)
    dup_block = client.post(
        "/api/bookings/BK-CUST2026-TST/refund",
        json={"amount": 100, "reason": "Duplicate attempt", "idempotency_key": "k_pend_2"},
        headers=fin1_h,
    )
    assert dup_block.status_code in (400, 409)

    # 3. Finance /api/refunds MUST immediately return this PENDING transaction with all 16 required fields
    fin_list = client.get("/api/refunds", headers=fin1_h)
    assert fin_list.status_code == 200
    rows = fin_list.json()
    assert len(rows) == 1
    item = rows[0]
    for field in [
        "refund_id", "booking_reference", "guest_name", "room_number", "room_type",
        "original_amount", "cancellation_charges", "refund_amount", "refund_type",
        "payment_method", "razorpay_payment_id", "razorpay_refund_id",
        "refund_reason", "refund_status", "created_at", "updated_at",
    ]:
        assert field in item, f"Missing field {field} in /api/refunds"
    assert item["refund_id"] == rf_id
    assert item["booking_reference"] == "BK-CUST2026-TST"
    assert item["guest_name"] == "Vikram Malhotra"
    assert item["room_number"] == "101"
    assert item["room_type"] == "Standard Room"
    assert item["original_amount"] == 6720.0
    assert item["cancellation_charges"] == 2000.0
    assert item["refund_amount"] == 4720.0
    assert item["refund_status"] == "PENDING"

    # 4. Cross-API consistency while PENDING: Bookings, Payments, Invoices, Dashboard must NOT treat as completed
    b_list = client.get("/api/bookings", headers=fin1_h).json()
    bk = next(x for x in b_list if x["reference"] == "BK-CUST2026-TST")
    assert bk["pay"] == "Paid"
    assert bk["refund_status"] == "PENDING"
    assert bk["refunded_amount"] == 0.0
    assert bk["pending_refund_amount"] == 4720.0

    p_list = client.get("/api/payments", headers=fin1_h).json()
    pay = next(x for x in p_list if x["razorpay_payment_id"] == "pay_live_sim_1")
    assert pay["status"] == "Paid"
    assert pay["refund_status"] == "PENDING"
    assert pay["refunded_amount"] == 0.0

    dash = client.get("/api/dashboard", headers=fin1_h).json()
    assert dash["total_refunds"] == 0.0
    assert dash["pending_refunds"] == 4720.0
    assert dash["revenue"] == 6720.0

    # 5. Multi-tenancy: Hotel 2 creates its own refund -> neither tenant sees the other's refund or syncs it
    h2_rf = client.post("/api/bookings/BK-H2-PEND-01/refund", json={"amount": 5000, "reason": "H2 test"}, headers=adm2_h)
    assert h2_rf.status_code == 200
    h2_rf_id = h2_rf.json()["refund"]["refund_id"]

    assert all(r["booking_reference"] != "BK-H2-PEND-01" for r in client.get("/api/refunds", headers=fin1_h).json())
    assert all(r["booking_reference"] != "BK-CUST2026-TST" for r in client.get("/api/refunds", headers=adm2_h).json())
    assert client.post(f"/api/refunds/{h2_rf_id}/sync", headers=fin1_h).status_code in (403, 404)
    assert client.post("/api/payments/2/refund", json={"amount": 500, "reason": "Attack"}, headers=fin1_h).status_code in (403, 404)

    # 6. Sync endpoint queries Razorpay API and transitions PENDING -> PROCESSING without creating a duplicate refund
    monkeypatch.setattr(razorpay_service, "fetch_refund", lambda rid: {"id": rid, "entity": "refund", "status": "processing"})
    sync_proc = client.post(f"/api/refunds/{rf_id}/sync", headers=fin1_h)
    assert sync_proc.status_code == 200
    assert sync_proc.json()["current_status"] == "PROCESSING"

    # 7. Verified refund.processed webhook transitions to PROCESSED, updates payment, invoice & dashboard
    wh_proc_body = json.dumps({
        "id": "evt_rf_proc_101",
        "event": "refund.processed",
        "payload": {"refund": {"entity": {"id": rzp_rf_id, "payment_id": "pay_live_sim_1", "amount": 472000, "status": "processed"}}},
    }).encode("utf-8")
    wh_sig = razorpay_service.create_mock_webhook_signature(wh_proc_body)
    assert client.post("/api/webhooks/razorpay", content=wh_proc_body, headers={"X-Razorpay-Signature": wh_sig}).status_code == 200

    # Duplicate webhook must be ignored idempotently
    wh_dup = client.post("/api/webhooks/razorpay", content=wh_proc_body, headers={"X-Razorpay-Signature": wh_sig})
    assert wh_dup.status_code == 200
    assert wh_dup.json()["status"] == "already_processed"

    rows_after = client.get("/api/refunds", headers=fin1_h).json()
    assert len(rows_after) == 1
    assert rows_after[0]["refund_id"] == rf_id
    assert rows_after[0]["refund_status"] == "PROCESSED"

    b_after = next(x for x in client.get("/api/bookings", headers=fin1_h).json() if x["reference"] == "BK-CUST2026-TST")
    assert b_after["pay"] == "Partially Refunded"
    assert b_after["refunded_amount"] == 4720.0

    dash_after = client.get("/api/dashboard", headers=fin1_h).json()
    assert dash_after["total_refunds"] == 4720.0
    assert dash_after["pending_refunds"] == 0.0
    assert dash_after["revenue"] == 2000.0  # 6720 - 4720 confirmed refund

    # 8. Webhook refund.failed on Hotel 2's PENDING refund restores Hotel 2's refundable balance cleanly
    h2_rzp_id = h2_rf.json()["refund"]["razorpay_refund_id"]
    wh_fail_body = json.dumps({
        "id": "evt_rf_fail_202",
        "event": "refund.failed",
        "payload": {"refund": {"entity": {"id": h2_rzp_id, "payment_id": "pay_live_sim_2", "amount": 500000, "status": "failed", "error_description": "Bank rejected"}}},
    }).encode("utf-8")
    wh_fail_sig = razorpay_service.create_mock_webhook_signature(wh_fail_body)
    assert client.post("/api/webhooks/razorpay", content=wh_fail_body, headers={"X-Razorpay-Signature": wh_fail_sig}).status_code == 200

    h2_sum = client.get("/api/bookings/BK-H2-PEND-01/refund-summary", headers=adm2_h).json()
    assert h2_sum["refund_status"] == "FAILED"
    assert h2_sum["refunded_amount"] == 0.0
    assert h2_sum["remaining_refundable"] == 11200.0
