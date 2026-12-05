import os
import sys
from decimal import Decimal
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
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
)


@pytest.fixture()
def policy_env(monkeypatch):
    settings.JWT_SECRET_KEY = "test-secret-key-with-at-least-32-characters-long"
    test_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr("app.database.connection.SessionLocal", TestingSession)
    monkeypatch.setattr("app.database.connection.engine", test_engine)
    monkeypatch.setattr("app.main.engine", test_engine)
    monkeypatch.setattr("app.main.init_db_with_retry", lambda *args, **kwargs: None)
    Base.metadata.create_all(bind=test_engine)

    with TestingSession() as db:
        t1 = Tenant(id=1, name="Hotel A", slug="hotel-a", code="H-A", is_active=True, status="Active")
        t2 = Tenant(id=2, name="Hotel B", slug="hotel-b", code="H-B", is_active=True, status="Active")
        db.add_all([t1, t2])
        db.flush()

        db.add_all([
            HotelSettings(id=1, tenant_id=1, hotel_name="Hotel A", timezone="Asia/Kolkata", check_in_time="14:00", cancellation_hours=48, no_show_charge="100%"),
            HotelSettings(id=2, tenant_id=2, hotel_name="Hotel B", timezone="America/New_York", check_in_time="15:00", cancellation_hours=24, no_show_charge="First night"),
        ])

        admin1 = User(email="admin@hotela.com", full_name="Admin A", password_hash=hash_password("Pass@123"), role="ADMIN", hotel_id=1, tenant_id=1)
        admin2 = User(email="admin@hotelb.com", full_name="Admin B", password_hash=hash_password("Pass@123"), role="ADMIN", hotel_id=2, tenant_id=2)
        db.add_all([admin1, admin2])

        rt1 = RoomType(id=1, tenant_id=1, name="Deluxe", base_price=Decimal("3000.00"), free_cancellation=True)
        rt1_nr = RoomType(id=2, tenant_id=1, name="Non-Refundable", base_price=Decimal("3000.00"), free_cancellation=False)
        rt2 = RoomType(id=3, tenant_id=2, name="Suite", base_price=Decimal("4000.00"), free_cancellation=True)
        db.add_all([rt1, rt1_nr, rt2])
        db.flush()

        rm1 = Room(id=1, tenant_id=1, number="101", floor=1, room_type_id=rt1.id, status="vac")
        rm1_nr = Room(id=2, tenant_id=1, number="102", floor=1, room_type_id=rt1_nr.id, status="vac")
        rm2 = Room(id=3, tenant_id=2, number="201", floor=2, room_type_id=rt2.id, status="vac")
        db.add_all([rm1, rm1_nr, rm2])
        db.flush()

        g1 = Guest(id=1, tenant_id=1, full_name="Guest A", email="ga@example.com", phone="9876543210")
        g2 = Guest(id=2, tenant_id=2, full_name="Guest B", email="gb@example.com", phone="9876500000")
        db.add_all([g1, g2])
        db.flush()

        ci_date = date(2026, 12, 20)
        co_date = date(2026, 12, 23)
        res_a = Reservation(
            id=1, tenant_id=1, reference="BK-POL-A1", guest_id=g1.id, room_id=rm1.id,
            source="Direct", check_in=ci_date, check_out=co_date,
            status="Confirmed", total_amount=Decimal("10000.00"),
        )
        res_nr = Reservation(
            id=2, tenant_id=1, reference="BK-POL-NR", guest_id=g1.id, room_id=rm1_nr.id,
            source="Direct", check_in=ci_date, check_out=co_date,
            status="Confirmed", total_amount=Decimal("10000.00"),
        )
        res_b = Reservation(
            id=3, tenant_id=2, reference="BK-POL-B1", guest_id=g2.id, room_id=rm2.id,
            source="Direct", check_in=ci_date, check_out=co_date,
            status="Confirmed", total_amount=Decimal("10000.00"),
        )
        db.add_all([res_a, res_nr, res_b])
        db.flush()

        db.add_all([
            Payment(id=1, tenant_id=1, reservation_id=res_a.id, amount=Decimal("10000.00"), method="Razorpay", status="Paid", razorpay_payment_id="pay_a1"),
            Payment(id=2, tenant_id=1, reservation_id=res_nr.id, amount=Decimal("10000.00"), method="Razorpay", status="Paid", razorpay_payment_id="pay_nr"),
            Payment(id=3, tenant_id=2, reservation_id=res_b.id, amount=Decimal("10000.00"), method="Razorpay", status="Paid", razorpay_payment_id="pay_b1"),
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
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_tiered_percentage_fixed_same_day_and_timezone(policy_env):
    client, TestingSession = policy_env
    h_a = _login(client, "admin@hotela.com")

    # Configure Hotel A tiered policy
    put_res = client.put(
        "/api/settings/cancellation-policy",
        headers=h_a,
        json={
            "timezone": "Asia/Kolkata",
            "cancellation_policy_active": True,
            "same_day_cancellation_enabled": True,
            "same_day_charge_type": "fixed",
            "same_day_charge_value": 1000.0,
            "tiers": [
                {"min_hours": 48, "max_hours": None, "charge_type": "percentage", "charge_value": 0, "enabled": True, "label": ">48h free"},
                {"min_hours": 24, "max_hours": 48, "charge_type": "percentage", "charge_value": 25, "enabled": True, "label": "24-48h 25%"},
                {"min_hours": 0, "max_hours": 24, "charge_type": "one_night", "charge_value": 1, "enabled": True, "label": "<24h 1-night"},
            ],
        },
    )
    assert put_res.status_code == 200, put_res.text

    ist = ZoneInfo("Asia/Kolkata")
    ci_local = datetime(2026, 12, 20, 14, 0, tzinfo=ist)

    with TestingSession() as db:
        r = db.get(Reservation, 1)
        r_nr = db.get(Reservation, 2)

        # > 48h (60h before): 0% -> ₹0 charge, ₹10,000 eligible
        s_60 = _compute_booking_refund_summary(db, r, preview_cancel_ts=ci_local - timedelta(hours=60))
        assert s_60["cancellation_charges"] == 0.0
        assert s_60["eligible_amount"] == 10000.0

        # Exactly 48h: 0%
        s_48 = _compute_booking_refund_summary(db, r, preview_cancel_ts=ci_local - timedelta(hours=48))
        assert s_48["cancellation_charges"] == 0.0

        # 36h (24-48h): 25% -> ₹2,500 charge, ₹7,500 eligible
        s_36 = _compute_booking_refund_summary(db, r, preview_cancel_ts=ci_local - timedelta(hours=36))
        assert s_36["cancellation_charges"] == 2500.0
        assert s_36["eligible_amount"] == 7500.0

        # Exactly 24h: 25%
        s_24 = _compute_booking_refund_summary(db, r, preview_cancel_ts=ci_local - timedelta(hours=24))
        assert s_24["cancellation_charges"] == 2500.0

        # < 24h (previous day 18:00, 20h before): one-night ₹3,000 -> ₹7,000 eligible
        s_20 = _compute_booking_refund_summary(db, r, preview_cancel_ts=ci_local - timedelta(hours=20))
        assert s_20["cancellation_charges"] == 3000.0
        assert s_20["eligible_amount"] == 7000.0

        # Same-day cancellation (2026-12-20 10:00 IST): fixed ₹1,000 -> ₹9,000 eligible
        s_same = _compute_booking_refund_summary(db, r, preview_cancel_ts=datetime(2026, 12, 20, 10, 0, tzinfo=ist))
        assert s_same["cancellation_charges"] == 1000.0
        assert s_same["eligible_amount"] == 9000.0

        # Non-refundable room type retains 1-night fee even > 48h before
        s_nr = _compute_booking_refund_summary(db, r_nr, preview_cancel_ts=ci_local - timedelta(hours=72))
        assert s_nr["cancellation_charges"] == 3000.0
        assert s_nr["eligible_amount"] == 7000.0


def test_cancellation_preview_and_multi_tenant_isolation(policy_env):
    client, _ = policy_env
    h_a = _login(client, "admin@hotela.com")
    h_b = _login(client, "admin@hotelb.com")

    # Preview endpoint works for own tenant and does not cancel booking
    prev = client.get("/api/bookings/BK-POL-A1/cancellation-preview", headers=h_a)
    assert prev.status_code == 200, prev.text
    assert prev.json()["booking_reference"] == "BK-POL-A1"
    assert prev.json()["hotel_timezone"] == "Asia/Kolkata"

    # Cross-tenant preview blocked
    cross_prev = client.get("/api/bookings/BK-POL-A1/cancellation-preview", headers=h_b)
    assert cross_prev.status_code in (403, 404)

    # Hotel B policy is independent (America/New_York, inactive tiered policy by default)
    pol_b = client.get("/api/settings/cancellation-policy", headers=h_b)
    assert pol_b.status_code == 200
    assert pol_b.json()["timezone"] == "America/New_York"
    assert pol_b.json()["cancellation_policy_active"] is False


def test_policy_snapshot_persistence_and_immutability(policy_env):
    client, TestingSession = policy_env
    h_a = _login(client, "admin@hotela.com")
    h_b = _login(client, "admin@hotelb.com")

    # Configure Hotel A with 25% charge for 24-48h and >48h free
    client.put(
        "/api/settings/cancellation-policy",
        headers=h_a,
        json={
            "timezone": "Asia/Kolkata",
            "cancellation_policy_active": True,
            "allow_manager_fee_waiver": True,
            "tiers": [
                {"min_hours": 48, "max_hours": None, "charge_type": "percentage", "charge_value": 0, "enabled": True, "label": ">48h free"},
                {"min_hours": 0, "max_hours": 48, "charge_type": "percentage", "charge_value": 25, "enabled": True, "label": "<48h 25%"},
            ],
        },
    )

    # Cancel booking BK-POL-A1 via status endpoint
    cancel_res = client.patch(
        "/api/bookings/BK-POL-A1/status",
        headers=h_a,
        json={"status": "Cancelled", "cancellation_reason": "Guest plan changed"},
    )
    assert cancel_res.status_code == 200, cancel_res.text

    with TestingSession() as db:
        r = db.get(Reservation, 1)
        assert r.cancellation_policy_snapshot_json is not None
        first_snap = r.cancellation_policy_snapshot_json

    summary_before = client.get("/api/bookings/BK-POL-A1/refund-summary", headers=h_a).json()

    # Change Hotel A policy to 80% charge after cancellation
    client.put(
        "/api/settings/cancellation-policy",
        headers=h_a,
        json={
            "cancellation_policy_active": True,
            "tiers": [
                {"min_hours": 0, "max_hours": None, "charge_type": "percentage", "charge_value": 80, "enabled": True, "label": "80% always"},
            ],
        },
    )

    # Historical cancellation calculation must NOT change
    summary_after = client.get("/api/bookings/BK-POL-A1/refund-summary", headers=h_a).json()
    assert summary_after["cancellation_charges"] == summary_before["cancellation_charges"]
    assert summary_after["eligible_amount"] == summary_before["eligible_amount"]

    # Repeated cancellation cannot overwrite the original snapshot
    client.patch(
        "/api/bookings/BK-POL-A1/status",
        headers=h_a,
        json={"status": "Cancelled", "cancellation_reason": "Duplicate cancel"},
    )
    with TestingSession() as db:
        r = db.get(Reservation, 1)
        assert r.cancellation_policy_snapshot_json == first_snap

    # Hotel B cannot access Hotel A's snapshot/summary
    assert client.get("/api/bookings/BK-POL-A1/refund-summary", headers=h_b).status_code in (403, 404)


def test_manager_fee_waiver_enforcement(policy_env, monkeypatch):
    from app.services.razorpay_service import razorpay_service
    from app.models import RefundTransaction
    from sqlalchemy import select

    client, TestingSession = policy_env
    h_a = _login(client, "admin@hotela.com")

    calls = []
    monkeypatch.setattr(razorpay_service, "create_refund", lambda **kw: calls.append(kw) or {"id": "rfnd_waive_1", "status": "processed"})

    # Disable manager fee waiver in Hotel A
    client.put(
        "/api/settings/cancellation-policy",
        headers=h_a,
        json={"cancellation_policy_active": True, "allow_manager_fee_waiver": False},
    )

    # Cancel non-refundable booking BK-POL-NR (has ₹3,000 fee)
    assert client.patch("/api/bookings/BK-POL-NR/status", headers=h_a, json={"status": "Cancelled"}).status_code == 200

    # Waiver disabled + waiver requested -> 403, no refund tx, no Razorpay call
    r_denied = client.post(
        "/api/bookings/BK-POL-NR/refund",
        headers=h_a,
        json={"payment_id": 2, "amount": 10000, "reason": "Waive attempt", "waive_cancellation_fee": True},
    )
    assert r_denied.status_code == 403
    assert len(calls) == 0
    with TestingSession() as db:
        assert db.scalars(select(RefundTransaction).where(RefundTransaction.reservation_id == 2)).all() == []

