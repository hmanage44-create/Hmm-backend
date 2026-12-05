import os
import sys
import json
import hmac
import hashlib
from decimal import Decimal
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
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

from app.main import app, _compute_booking_refund_summary
from app.database.connection import Base, get_db
from app.core.config import settings
from app.core.security import hash_password
from app.models import (
    Tenant,
    User,
    RoomType,
    Room,
    Guest,
    Reservation,
    Payment,
    HotelSettings,
    RefundTransaction,
)
from app.services.razorpay_service import razorpay_service


@pytest.fixture()
def staging_env(monkeypatch):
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
        t1 = Tenant(id=1, name="Staging Hotel A", slug="staging-a", code="STG-A", is_active=True, status="Active")
        t2 = Tenant(id=2, name="Staging Hotel B", slug="staging-b", code="STG-B", is_active=True, status="Active")
        db.add_all([t1, t2])
        db.flush()

        db.add_all([
            HotelSettings(id=1, tenant_id=1, hotel_name="Staging Hotel A", timezone="Asia/Kolkata", check_in_time="14:00", cancellation_hours=48, no_show_charge="100%"),
            HotelSettings(id=2, tenant_id=2, hotel_name="Staging Hotel B", timezone="America/New_York", check_in_time="15:00", cancellation_hours=72, no_show_charge="First night"),
        ])

        admin_a = User(email="admin@staginga.com", full_name="Admin A", password_hash=hash_password("Pass@123"), role="ADMIN", hotel_id=1, tenant_id=1)
        admin_b = User(email="admin@stagingb.com", full_name="Admin B", password_hash=hash_password("Pass@123"), role="ADMIN", hotel_id=2, tenant_id=2)
        db.add_all([admin_a, admin_b])

        rt_a = RoomType(id=1, tenant_id=1, name="Deluxe", base_price=Decimal("2000.00"), free_cancellation=True)
        rt_b = RoomType(id=2, tenant_id=2, name="Suite", base_price=Decimal("4000.00"), free_cancellation=True)
        db.add_all([rt_a, rt_b])
        db.flush()

        rm_a1 = Room(id=1, tenant_id=1, number="101", floor=1, room_type_id=rt_a.id, status="vac")
        rm_a2 = Room(id=2, tenant_id=1, number="102", floor=1, room_type_id=rt_a.id, status="vac")
        rm_a3 = Room(id=3, tenant_id=1, number="103", floor=1, room_type_id=rt_a.id, status="vac")
        rm_a4 = Room(id=4, tenant_id=1, number="104", floor=1, room_type_id=rt_a.id, status="vac")
        rm_b1 = Room(id=5, tenant_id=2, number="201", floor=2, room_type_id=rt_b.id, status="vac")
        db.add_all([rm_a1, rm_a2, rm_a3, rm_a4, rm_b1])
        db.flush()

        g_a = Guest(id=1, tenant_id=1, full_name="Staging Guest A", email="ga@staging.com", phone="9876543210")
        g_b = Guest(id=2, tenant_id=2, full_name="Staging Guest B", email="gb@staging.com", phone="9876500000")
        db.add_all([g_a, g_b])
        db.flush()

        ci_far = date.today() + timedelta(days=10)
        ci_near = date.today()
        res_free = Reservation(id=1, tenant_id=1, reference="BK-STG-FREE", guest_id=g_a.id, room_id=rm_a1.id, source="Direct", check_in=ci_far, check_out=ci_far + timedelta(days=3), status="Confirmed", total_amount=Decimal("6000.00"))
        res_noshow = Reservation(id=2, tenant_id=1, reference="BK-STG-NOSHOW", guest_id=g_a.id, room_id=rm_a2.id, source="Direct", check_in=ci_near, check_out=ci_near + timedelta(days=3), status="Confirmed", total_amount=Decimal("6000.00"))
        res_part = Reservation(id=3, tenant_id=1, reference="BK-STG-PART", guest_id=g_a.id, room_id=rm_a3.id, source="Direct", check_in=ci_near, check_out=ci_near + timedelta(days=3), status="Confirmed", total_amount=Decimal("6000.00"))
        res_b = Reservation(id=4, tenant_id=2, reference="BK-STG-B1", guest_id=g_b.id, room_id=rm_b1.id, source="Direct", check_in=ci_far, check_out=ci_far + timedelta(days=2), status="Confirmed", total_amount=Decimal("8000.00"))
        db.add_all([res_free, res_noshow, res_part, res_b])
        db.flush()

        db.add_all([
            Payment(id=1, tenant_id=1, reservation_id=res_free.id, amount=Decimal("6000.00"), method="Razorpay", status="Paid", razorpay_order_id="order_stg_1", razorpay_payment_id="pay_stg_free_1"),
            Payment(id=2, tenant_id=1, reservation_id=res_noshow.id, amount=Decimal("6000.00"), method="Razorpay", status="Paid", razorpay_order_id="order_stg_2", razorpay_payment_id="pay_stg_noshow_2"),
            Payment(id=3, tenant_id=1, reservation_id=res_part.id, amount=Decimal("6000.00"), method="Razorpay", status="Paid", razorpay_order_id="order_stg_3", razorpay_payment_id="pay_stg_part_3"),
            Payment(id=4, tenant_id=2, reservation_id=res_b.id, amount=Decimal("8000.00"), method="Razorpay", status="Paid", razorpay_order_id="order_stg_4", razorpay_payment_id="pay_stg_b_4"),
        ])
        db.commit()

    def override_get_db():
        with TestingSession() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client, TestingSession
    app.dependency_overrides.clear()


def _login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": "Pass@123"})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_staging_acceptance_all_six_scenarios(staging_env, monkeypatch):
    client, TestingSession = staging_env
    h_a = _login(client, "admin@staginga.com")
    h_b = _login(client, "admin@stagingb.com")

    # 1. Hotel A & Hotel B isolation
    assert client.put(
        "/api/settings/cancellation-policy",
        headers=h_a,
        json={
            "timezone": "Asia/Kolkata",
            "cancellation_policy_active": True,
            "tiers": [
                {"min_hours": 48, "max_hours": None, "charge_type": "percentage", "charge_value": 0, "enabled": True, "label": ">48h free"},
                {"min_hours": 24, "max_hours": 48, "charge_type": "percentage", "charge_value": 25, "enabled": True, "label": "24-48h 25%"},
                {"min_hours": 0, "max_hours": 24, "charge_type": "one_night", "charge_value": 1, "enabled": True, "label": "<24h 1-night"},
            ],
        },
    ).status_code == 200

    assert client.get("/api/bookings/BK-STG-B1/cancellation-preview", headers=h_a).status_code in (403, 404)
    assert client.get("/api/bookings/BK-STG-FREE/cancellation-preview", headers=h_b).status_code in (403, 404)
    assert client.get("/api/settings/cancellation-policy", headers=h_b).json()["cancellation_policy_active"] is False

    # 2. Free cancellation (>48h, ₹6,000 paid -> ₹0 fee, ₹6,000 eligible)
    prev_free = client.get("/api/bookings/BK-STG-FREE/cancellation-preview", headers=h_a).json()
    assert prev_free["cancellation_charges"] == 0.0
    assert prev_free["eligible_amount"] == 6000.0

    # 3 & 4. 24-48h (25% -> ₹1,500 fee, ₹4,500 eligible) and <24h (one-night ₹2,000 fee, ₹4,000 eligible)
    ist = ZoneInfo("Asia/Kolkata")
    with TestingSession() as db:
        r_free = db.get(Reservation, 1)
        ci_dt = datetime(r_free.check_in.year, r_free.check_in.month, r_free.check_in.day, 14, 0, tzinfo=ist)
        s_36 = _compute_booking_refund_summary(db, r_free, preview_cancel_ts=ci_dt - timedelta(hours=36))
        assert s_36["cancellation_charges"] == 1500.0
        assert s_36["eligible_amount"] == 4500.0
        s_12 = _compute_booking_refund_summary(db, r_free, preview_cancel_ts=ci_dt - timedelta(hours=12))
        assert s_12["cancellation_charges"] == 2000.0
        assert s_12["eligible_amount"] == 4000.0

    # 5. No-show (100% -> ₹6,000 fee, ₹0 eligible, NOT_ELIGIBLE, 0 Razorpay calls)
    calls = []
    monkeypatch.setattr(
        razorpay_service,
        "create_refund",
        lambda **kw: calls.append(kw) or {"id": "rfnd_stg_part_4000", "status": "pending", "amount": kw["amount_in_paise"]},
    )
    assert client.patch("/api/bookings/BK-STG-NOSHOW/status", headers=h_a, json={"status": "No-show"}).status_code == 200
    ns_sum = client.get("/api/bookings/BK-STG-NOSHOW/refund-summary", headers=h_a).json()
    assert ns_sum["cancellation_charges"] == 6000.0
    assert ns_sum["eligible_amount"] == 0.0
    assert ns_sum["refund_status"] == "NOT_ELIGIBLE"
    assert client.post("/api/bookings/BK-STG-NOSHOW/refund", headers=h_a, json={"payment_id": 2, "reason": "No show"}).status_code == 400
    assert len(calls) == 0

    # 6. Razorpay Test Mode Partial Refund (₹6,000 paid, ₹2,000 fee -> ₹4,000 refund)
    assert client.patch("/api/bookings/BK-STG-PART/status", headers=h_a, json={"status": "Cancelled", "cancellation_reason": "Late cancel"}).status_code == 200
    rf_res = client.post("/api/bookings/BK-STG-PART/refund", headers=h_a, json={"payment_id": 3, "amount": 4000, "reason": "Late cancellation partial refund"})
    assert rf_res.status_code == 200, rf_res.text
    rf_data = rf_res.json()["refund"]
    assert rf_data["razorpay_refund_id"] == "rfnd_stg_part_4000"
    assert rf_data["refund_status"] == "PENDING"
    assert len(calls) == 1 and calls[0]["amount_in_paise"] == 400000

    # Verify Finance -> Refunds lists it
    fin_list = client.get("/api/refunds", headers=h_a).json()
    assert any(x["razorpay_refund_id"] == "rfnd_stg_part_4000" for x in fin_list)

    # Verify webhook refund.processed updates status to PROCESSED
    wh_payload = json.dumps({
        "event": "refund.processed",
        "payload": {"refund": {"entity": {"id": "rfnd_stg_part_4000", "payment_id": "pay_stg_part_3", "amount": 400000, "status": "processed"}}},
    }).encode("utf-8")
    sig = hmac.new(settings.RAZORPAY_WEBHOOK_SECRET.encode("utf-8"), wh_payload, hashlib.sha256).hexdigest()
    wh_res = client.post("/api/webhooks/razorpay", content=wh_payload, headers={"X-Razorpay-Signature": sig, "Content-Type": "application/json"})
    assert wh_res.status_code == 200, wh_res.text
    assert client.get("/api/bookings/BK-STG-PART/refund-summary", headers=h_a).json()["refunds"][0]["refund_status"] == "PROCESSED"
