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
    Offer, HotelSettings, OperationalRecord, Role, RefundTransaction,
    ServiceRequest, WebhookSubscription, Amenity
)
from app.services.razorpay_service import razorpay_service


@pytest.fixture()
def env(monkeypatch):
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
            HotelSettings(id=1, tenant_id=1, hotel_name="Grand Meridian Chennai", gst_percent=Decimal("12.00"), cancellation_hours=48, no_show_charge="First night"),
            HotelSettings(id=2, tenant_id=2, hotel_name="Royal Palace New Delhi", gst_percent=Decimal("12.00"), cancellation_hours=24, no_show_charge="First night"),
        ])

        admin1 = User(email="admin@hotel1.com", full_name="Admin One", password_hash=hash_password("Pass@123"), role="ADMIN", hotel_id=1, tenant_id=1)
        finance1 = User(email="finance@hotel1.com", full_name="Finance One", password_hash=hash_password("Pass@123"), role="FINANCE", hotel_id=1, tenant_id=1)
        hk1 = User(email="hk@hotel1.com", full_name="Housekeeper One", password_hash=hash_password("Pass@123"), role="HOUSEKEEPING", hotel_id=1, tenant_id=1)
        admin2 = User(email="admin@hotel2.com", full_name="Admin Two", password_hash=hash_password("Pass@123"), role="ADMIN", hotel_id=2, tenant_id=2)
        db.add_all([admin1, finance1, hk1, admin2])

        rt1 = RoomType(id=1, tenant_id=1, name="Deluxe Room", base_price=Decimal("3500.00"), free_cancellation=True)
        rt2 = RoomType(id=2, tenant_id=2, name="Suite Room", base_price=Decimal("8000.00"), free_cancellation=True)
        db.add_all([rt1, rt2])
        db.flush()

        rm1 = Room(id=1, tenant_id=1, number="101", floor=1, room_type_id=rt1.id, status="vac")
        rm1b = Room(id=2, tenant_id=1, number="102", floor=1, room_type_id=rt1.id, status="vac")
        rm2 = Room(id=3, tenant_id=2, number="201", floor=2, room_type_id=rt2.id, status="vac")
        db.add_all([rm1, rm1b, rm2])
        db.flush()

        g1 = Guest(id=1, tenant_id=1, full_name="Arjun Rao", email="arjun@example.com", phone="9876543210")
        g2 = Guest(id=2, tenant_id=2, full_name="Meera Kapur", email="meera@example.com", phone="9876543299")
        db.add_all([g1, g2])
        db.flush()

        # Future booking (eligible for 100% free cancellation >=48h before check-in)
        res_free = Reservation(
            id=1, tenant_id=1, reference="BK-REFUND-FREE", guest_id=g1.id, room_id=rm1.id,
            source="Direct", check_in=date.today() + timedelta(days=10), check_out=date.today() + timedelta(days=12),
            status="Confirmed", total_amount=Decimal("7000.00")
        )
        # Near check-in booking (<48h before check-in -> 1-night fee ₹3500 retained)
        res_late = Reservation(
            id=2, tenant_id=1, reference="BK-REFUND-LATE", guest_id=g1.id, room_id=rm1b.id,
            source="Direct", check_in=date.today() + timedelta(days=1), check_out=date.today() + timedelta(days=3),
            status="Confirmed", total_amount=Decimal("7000.00")
        )
        # Hotel 2 booking (for cross-tenant isolation testing)
        res_h2 = Reservation(
            id=3, tenant_id=2, reference="BK-HOTEL2-001", guest_id=g2.id, room_id=rm2.id,
            source="Direct", check_in=date.today() + timedelta(days=10), check_out=date.today() + timedelta(days=12),
            status="Cancelled", total_amount=Decimal("16000.00"), cancelled_at=datetime.now(timezone.utc),
            cancellation_reason="Guest cancelled"
        )
        db.add_all([res_free, res_late, res_h2])
        db.flush()

        p_free = Payment(
            id=1, tenant_id=1, reservation_id=res_free.id, amount=Decimal("7840.00"), method="Razorpay", status="Paid",
            razorpay_order_id="order_test_free_1", razorpay_payment_id="pay_test_free_1", transaction_reference="pay_test_free_1"
        )
        p_late = Payment(
            id=2, tenant_id=1, reservation_id=res_late.id, amount=Decimal("7840.00"), method="Razorpay", status="Paid",
            razorpay_order_id="order_test_late_2", razorpay_payment_id="pay_test_late_2", transaction_reference="pay_test_late_2"
        )
        p_h2 = Payment(
            id=3, tenant_id=2, reservation_id=res_h2.id, amount=Decimal("17920.00"), method="Razorpay", status="Paid",
            razorpay_order_id="order_test_h2_3", razorpay_payment_id="pay_test_h2_3", transaction_reference="pay_test_h2_3"
        )
        db.add_all([p_free, p_late, p_h2])

        # Roles for RBAC checks
        db.add(Role(tenant_id=1, name="Housekeeping", code="HOUSEKEEPING", permissions=json.dumps({
            "/": {"view": True},
            "/housekeeping": {"view": True, "edit": True},
            "/guests": {"view": False, "edit": False},
            "/bookings": {"view": False, "edit": False},
            "/finance": {"view": False, "edit": False},
        })))
        db.add(Role(tenant_id=1, name="Finance", code="FINANCE", permissions=json.dumps({
            "/": {"view": True},
            "/finance": {"view": True, "create": True, "edit": True, "approve": True},
            "/bookings": {"view": True, "edit": True, "approve": True},
        })))

        # Records for edit tests (project_progress & generic)
        db.add(OperationalRecord(
            id=10, tenant_id=1, category="project_progress", title="Phase 1",
            status="Completed", data=json.dumps({"phase_number": 1, "name": "Requirements & Project Planning", "completed": 100, "pending": 0})
        ))
        db.add(OperationalRecord(
            id=11, tenant_id=2, category="guests_complaints", title="Complaint H2",
            status="Open", data=json.dumps({"Ticket": "TKT-2001", "Guest Name": "Meera Kapur"})
        ))
        db.add(ServiceRequest(
            id=1, request_id="SR-2026-00099", hotel_id=1, guest_id=1, reservation_id=1,
            guest_name="Arjun Rao", room_number="101", service_type="Extra Pillow", status="Pending"
        ))
        db.add(Offer(
            id=1, tenant_id=1, name="Early Bird", code="EARLY10", discount_type="percent",
            discount_value=Decimal("10.00"), starts_on=date.today(), ends_on=date.today() + timedelta(days=30), active=True
        ))
        db.add(Offer(
            id=2, tenant_id=2, name="Delhi VIP", code="DELHI20", discount_type="percent",
            discount_value=Decimal("20.00"), starts_on=date.today(), ends_on=date.today() + timedelta(days=30), active=True
        ))
        db.add(WebhookSubscription(
            id=1, tenant_id=1 if hasattr(WebhookSubscription, "tenant_id") else None,
            hotel_id=1, name="Booking Webhook", type="outgoing", url="https://example.com/hook", status="Active"
        )) if False else db.add(WebhookSubscription(
            id=1, hotel_id=1, name="Booking Webhook", type="outgoing", url="https://example.com/hook", status="Active"
        ))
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


def test_full_and_partial_refund_lifecycle(env):
    client, _ = env
    fin_tok = _login(client, "finance@hotel1.com")
    headers = {"Authorization": f"Bearer {fin_tok}"}

    # Cannot refund before cancellation
    pre_sum = client.get("/api/bookings/BK-REFUND-FREE/refund-summary", headers=headers)
    assert pre_sum.status_code == 200
    assert pre_sum.json()["refund_status"] == "NOT_ELIGIBLE"
    pre_post = client.post("/api/bookings/BK-REFUND-FREE/refund", json={"reason": "Too early"}, headers=headers)
    assert pre_post.status_code == 400

    # Naive manual status flip on Razorpay payment must be blocked
    naive_flip = client.patch("/api/payments/1", json={"status": "Refunded"}, headers=headers)
    assert naive_flip.status_code == 400

    # Cancel booking cleanly with reason
    canc = client.patch("/api/bookings/BK-REFUND-FREE/status", json={"status": "Cancelled", "reason": "Flight delayed"}, headers=headers)
    assert canc.status_code == 200

    # Verify eligibility summary
    sum_res = client.get("/api/bookings/BK-REFUND-FREE/refund-summary", headers=headers)
    assert sum_res.status_code == 200
    sdata = sum_res.json()
    assert sdata["refund_status"] == "ELIGIBLE"
    assert sdata["original_paid_amount"] == 7840.0
    assert sdata["cancellation_charges"] == 0.0
    assert sdata["eligible_amount"] == 7840.0
    assert sdata["remaining_refundable"] == 7840.0
    assert sdata["cancellation_reason"] == "Flight delayed"

    # Over-refund rejected
    over = client.post("/api/bookings/BK-REFUND-FREE/refund", json={"amount": 9000, "reason": "Over"}, headers=headers)
    assert over.status_code == 400

    # Partial refund #1 (₹3,000) with idempotency key
    idem_key = "idem_partial_1"
    rf1 = client.post(
        "/api/bookings/BK-REFUND-FREE/refund",
        json={"amount": 3000, "refund_type": "PARTIAL", "reason": "First installment", "idempotency_key": idem_key},
        headers=headers,
    )
    assert rf1.status_code == 200, rf1.text
    d1 = rf1.json()
    assert d1["refund"]["refund_amount"] == 3000.0
    assert d1["refund"]["refund_status"] == "PROCESSED"
    assert d1["refund"]["razorpay_refund_id"].startswith("rfnd_test_")
    assert d1["summary"]["refund_status"] == "PARTIALLY_REFUNDED"
    assert d1["summary"]["refunded_amount"] == 3000.0
    assert d1["summary"]["remaining_refundable"] == 4840.0

    # Duplicate request with same idempotency_key returns existing refund safely
    rf1_dup = client.post(
        "/api/bookings/BK-REFUND-FREE/refund",
        json={"amount": 3000, "refund_type": "PARTIAL", "reason": "First installment", "idempotency_key": idem_key},
        headers=headers,
    )
    assert rf1_dup.status_code == 200
    assert rf1_dup.json().get("idempotent") is True
    assert rf1_dup.json()["refund"]["refund_id"] == d1["refund"]["refund_id"]

    # Remaining partial/full refund #2 (₹4,840)
    rf2 = client.post(
        "/api/bookings/BK-REFUND-FREE/refund",
        json={"amount": 4840, "reason": "Remaining refund"},
        headers=headers,
    )
    assert rf2.status_code == 200, rf2.text
    d2 = rf2.json()
    assert d2["summary"]["refund_status"] == "REFUNDED"
    assert d2["summary"]["remaining_refundable"] == 0.0
    assert d2["summary"]["refunded_amount"] == 7840.0

    # Further refund blocked (409)
    rf3 = client.post("/api/bookings/BK-REFUND-FREE/refund", json={"amount": 100, "reason": "Extra"}, headers=headers)
    assert rf3.status_code == 409

    # Check invoices, dashboard, refunds ledger, and cancellation report reflect refunds accurately
    inv_res = client.get("/api/invoices", headers=headers)
    assert inv_res.status_code == 200
    inv = next(i for i in inv_res.json() if i["booking_reference"] == "BK-REFUND-FREE")
    assert inv["refunded_amount"] == 7840.0
    assert inv["amount_paid"] == 0.0
    assert inv["payment_status"] == "Refunded"

    dash = client.get("/api/dashboard", headers=headers).json()
    assert dash["total_refunds"] == 7840.0
    assert dash["revenue"] == 7840.0  # 15680 gross - 7840 refunded = 7840 net

    rep = client.get("/api/reports/cancellation-refund", headers=headers).json()
    assert rep["cancellations"] >= 1
    assert rep["refund_amount"] == 7840.0

    rf_list = client.get("/api/refunds", headers=headers).json()
    assert len(rf_list) == 2


def test_late_cancellation_policy_and_refund_webhook(env):
    client, SessionCls = env
    admin_tok = _login(client, "admin@hotel1.com")
    headers = {"Authorization": f"Bearer {admin_tok}"}

    # Cancel late booking (<48h before check-in)
    c = client.patch("/api/bookings/BK-REFUND-LATE/status", json={"status": "Cancelled", "reason": "Late cancel"}, headers=headers)
    assert c.status_code == 200

    s = client.get("/api/bookings/BK-REFUND-LATE/refund-summary", headers=headers).json()
    assert s["cancellation_charges"] == 3500.0
    assert s["eligible_amount"] == 4340.0  # 7840 - 3500

    # Attempting refund above policy cap without waive_cancellation_fee fails
    bad = client.post("/api/bookings/BK-REFUND-LATE/refund", json={"amount": 5000, "reason": "Too high"}, headers=headers)
    assert bad.status_code == 400

    # Refund policy-eligible amount (₹4,340) -> Partially Refunded
    ok = client.post("/api/bookings/BK-REFUND-LATE/refund", json={"amount": 4340, "reason": "Within policy"}, headers=headers)
    assert ok.status_code == 200
    rzp_rfnd_id = ok.json()["refund"]["razorpay_refund_id"]

    # Simulate Razorpay refund.failed webhook -> must revert payment refunded amount cleanly!
    fail_payload = {
        "id": "evt_rf_fail_1",
        "event": "refund.failed",
        "payload": {
            "refund": {
                "entity": {
                    "id": rzp_rfnd_id,
                    "payment_id": "pay_test_late_2",
                    "amount": 434000,
                    "status": "failed",
                    "error_description": "Bank gateway timeout",
                }
            }
        }
    }
    raw = json.dumps(fail_payload).encode("utf-8")
    sig = razorpay_service.create_mock_webhook_signature(raw)
    wh_bad = client.post("/api/webhooks/razorpay", content=raw, headers={"X-Razorpay-Signature": "wrong"})
    assert wh_bad.status_code == 400

    wh_ok = client.post("/api/webhooks/razorpay", content=raw, headers={"X-Razorpay-Signature": sig})
    assert wh_ok.status_code == 200

    s_after = client.get("/api/bookings/BK-REFUND-LATE/refund-summary", headers=headers).json()
    assert s_after["refund_status"] == "FAILED"
    assert s_after["refunded_amount"] == 0.0


def test_cross_tenant_isolation_and_rbac_security(env):
    client, _ = env
    admin1_tok = _login(client, "admin@hotel1.com")
    admin2_tok = _login(client, "admin@hotel2.com")
    hk1_tok = _login(client, "hk@hotel1.com")

    h1 = {"Authorization": f"Bearer {admin1_tok}"}
    h2 = {"Authorization": f"Bearer {admin2_tok}"}
    hk_h = {"Authorization": f"Bearer {hk1_tok}"}

    # Cross-tenant refund read/process blocked
    assert client.get("/api/bookings/BK-HOTEL2-001/refund-summary", headers=h1).status_code in (403, 404)
    assert client.post("/api/bookings/BK-HOTEL2-001/refund", json={"amount": 1000, "reason": "Attack"}, headers=h1).status_code in (403, 404)

    # Hotel 2 refunds its own booking, Hotel 1 cannot see it in /api/refunds
    r2 = client.post("/api/bookings/BK-HOTEL2-001/refund", json={"amount": 5000, "reason": "H2 partial"}, headers=h2)
    assert r2.status_code == 200
    h1_refunds = client.get("/api/refunds", headers=h1).json()
    assert all(x["booking_reference"] != "BK-HOTEL2-001" for x in h1_refunds)

    # Cross-tenant Edit blocks
    assert client.put("/api/bookings/BK-HOTEL2-001", json={"total_amount": 999}, headers=h1).status_code in (403, 404)
    assert client.put("/api/guests/2", json={"full_name": "Hacked"}, headers=h1).status_code in (403, 404)
    assert client.put("/api/records/11", json={"title": "Hacked", "data": {}}, headers=h1).status_code in (403, 404)
    assert client.put("/api/offers/2", json={"name": "Hacked Offer"}, headers=h1).status_code in (403, 404)

    # RBAC Unauthorized Edit blocks (Housekeeping cannot edit Guests, Bookings, Finance, or Refunds)
    assert client.put("/api/guests/1", json={"full_name": "Arjun Modified"}, headers=hk_h).status_code == 403
    assert client.put("/api/bookings/BK-REFUND-FREE", json={"total_amount": 1}, headers=hk_h).status_code == 403
    assert client.post("/api/bookings/BK-REFUND-FREE/refund", json={"amount": 100, "reason": "HK"}, headers=hk_h).status_code == 403


def test_edit_persistence_across_modules(env):
    client, _ = env
    admin_tok = _login(client, "admin@hotel1.com")
    h = {"Authorization": f"Bearer {admin_tok}"}

    # 1. OperationalRecord project_progress edit (verifies UnboundLocalError fix)
    rec_upd = client.put("/api/records/10", json={
        "title": "Phase 1 Updated",
        "status": "In Progress",
        "data": {"phase_number": 1, "name": "Requirements & Planning", "completed": 85, "pending": 15}
    }, headers=h)
    assert rec_upd.status_code == 200, rec_upd.text
    assert rec_upd.json()["status"] == "In Progress"

    # 2. Offer full edit
    off_upd = client.put("/api/offers/1", json={
        "name": "Early Bird Revised", "code": "EARLY25", "discount_type": "percent", "discount_value": 25
    }, headers=h)
    assert off_upd.status_code == 200, off_upd.text
    assert off_upd.json()["code"] == "EARLY25"
    assert off_upd.json()["discount_value"] == 25.0

    # 3. Booking edit (room reassignment, dates, amount)
    new_in = (date.today() + timedelta(days=15)).isoformat()
    new_out = (date.today() + timedelta(days=18)).isoformat()
    bk_upd = client.put("/api/bookings/BK-REFUND-FREE", json={
        "room_id": 2, "check_in": new_in, "check_out": new_out, "total_amount": 9500, "status": "Modified"
    }, headers=h)
    assert bk_upd.status_code == 200, bk_upd.text
    bk_get = client.get("/api/bookings/BK-REFUND-FREE", headers=h).json()
    assert bk_get["room_id"] == 2
    assert bk_get["amt"] == 9500.0
    assert bk_get["st"] == "Modified"

    # 4. Guest edit
    g_upd = client.put("/api/guests/1", json={
        "full_name": "Arjun Rao Updated",
        "phone": "9876543211",
        "identification_number": "Aadhaar Card: 123456789012",
        "notes": "Updated VIP"
    }, headers=h)
    assert g_upd.status_code == 200, g_upd.text
    assert g_upd.json()["full_name"] == "Arjun Rao Updated"

    # 5. ServiceRequest edit
    sr_upd = client.put("/api/service-requests/SR-2026-00099", json={"status": "Completed", "notes": "Delivered"}, headers=h)
    assert sr_upd.status_code == 200, sr_upd.text
    assert sr_upd.json()["status"] == "Completed"

    # 6. Settings edit
    set_upd = client.put("/api/settings", json={
        "hotel_name": "Grand Meridian Updated", "check_in_time": "15:00", "check_out_time": "11:00",
        "currency": "INR", "timezone": "Asia/Kolkata", "gst_percent": 18, "cancellation_hours": 72, "no_show_charge": "First night"
    }, headers=h)
    assert set_upd.status_code == 200, set_upd.text
    assert set_upd.json()["cancellation_hours"] == 72

    # 7. Room & RoomType edit
    rm_upd = client.put("/api/rooms/1", json={"number": "101A", "floor": 1, "room_type_id": 1, "status": "vac"}, headers=h)
    assert rm_upd.status_code == 200, rm_upd.text
    assert rm_upd.json()["number"] == "101A"
