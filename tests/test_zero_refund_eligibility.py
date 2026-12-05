import os
import sys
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
def refund_zero_env(monkeypatch):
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
        admin2 = User(email="admin@hotel2.com", full_name="Admin Two", password_hash=hash_password("Pass@123"), role="ADMIN", hotel_id=2, tenant_id=2)
        db.add_all([admin1, admin2])

        # Room type with 1-night rate = 3500 (full charge on ₹3500 paid -> ₹0 eligible)
        rt_full = RoomType(id=1, tenant_id=1, name="Deluxe Room", base_price=Decimal("3500.00"), free_cancellation=True)
        # Room type with 1-night rate = 2000 (partial charge on ₹3500 paid -> ₹1500 eligible)
        rt_partial = RoomType(id=2, tenant_id=1, name="Standard Room", base_price=Decimal("2000.00"), free_cancellation=True)
        rt_t2 = RoomType(id=3, tenant_id=2, name="Royal Suite", base_price=Decimal("5000.00"), free_cancellation=True)
        db.add_all([rt_full, rt_partial, rt_t2])
        db.flush()

        rm_full = Room(id=1, tenant_id=1, number="101", floor=1, room_type_id=rt_full.id, status="vac")
        rm_partial = Room(id=2, tenant_id=1, number="102", floor=1, room_type_id=rt_partial.id, status="vac")
        rm_free = Room(id=3, tenant_id=1, number="103", floor=1, room_type_id=rt_full.id, status="vac")
        rm_hist = Room(id=4, tenant_id=1, number="104", floor=1, room_type_id=rt_full.id, status="vac")
        rm_t2 = Room(id=5, tenant_id=2, number="201", floor=2, room_type_id=rt_t2.id, status="vac")
        db.add_all([rm_full, rm_partial, rm_free, rm_hist, rm_t2])
        db.flush()

        g1 = Guest(id=1, tenant_id=1, full_name="Vikram Malhotra", email="vikram@example.com", phone="9876543210")
        g2 = Guest(id=2, tenant_id=2, full_name="Ananya Kapoor", email="ananya@example.com", phone="9876500000")
        db.add_all([g1, g2])
        db.flush()

        now_utc = datetime.now(timezone.utc)

        # 1. Full cancellation charge: ₹3,500 paid, ₹3,500 1-night fee -> ₹0 eligible
        res_zero = Reservation(
            id=1, tenant_id=1, reference="BK-ZERO-001", guest_id=g1.id, room_id=rm_full.id,
            source="Direct", check_in=date.today(), check_out=date.today() + timedelta(days=1),
            status="Cancelled", total_amount=Decimal("3500.00"),
            cancelled_at=now_utc, cancellation_reason="Guest cancelled last minute"
        )
        # 2. Partial cancellation charge: ₹3,500 paid, ₹2,000 1-night fee -> ₹1,500 eligible
        res_partial = Reservation(
            id=2, tenant_id=1, reference="BK-PART-002", guest_id=g1.id, room_id=rm_partial.id,
            source="Direct", check_in=date.today(), check_out=date.today() + timedelta(days=2),
            status="Cancelled", total_amount=Decimal("3500.00"),
            cancelled_at=now_utc, cancellation_reason="Travel plan changed"
        )
        # 3. No cancellation charge: ₹3,500 paid, cancelled >24h before check-in -> ₹3,500 eligible
        res_free = Reservation(
            id=3, tenant_id=1, reference="BK-FREE-003", guest_id=g1.id, room_id=rm_free.id,
            source="Direct", check_in=date.today() + timedelta(days=5), check_out=date.today() + timedelta(days=6),
            status="Cancelled", total_amount=Decimal("3500.00"),
            cancelled_at=now_utc, cancellation_reason="Early cancellation"
        )
        # 4. Existing PENDING and PROCESSED refund records
        res_hist = Reservation(
            id=4, tenant_id=1, reference="BK-HIST-004", guest_id=g1.id, room_id=rm_hist.id,
            source="Direct", check_in=date.today() + timedelta(days=4), check_out=date.today() + timedelta(days=6),
            status="Cancelled", total_amount=Decimal("7000.00"),
            cancelled_at=now_utc, cancellation_reason="Duplicate booking"
        )
        # Tenant 2 booking
        res_t2 = Reservation(
            id=5, tenant_id=2, reference="BK-T2-005", guest_id=g2.id, room_id=rm_t2.id,
            source="Direct", check_in=date.today() + timedelta(days=4), check_out=date.today() + timedelta(days=5),
            status="Cancelled", total_amount=Decimal("5000.00"),
            cancelled_at=now_utc, cancellation_reason="Cancelled"
        )
        db.add_all([res_zero, res_partial, res_free, res_hist, res_t2])
        db.flush()

        p_zero = Payment(id=1, tenant_id=1, reservation_id=res_zero.id, amount=Decimal("3500.00"), method="Razorpay", status="Paid", razorpay_order_id="order_zero_1", razorpay_payment_id="pay_zero_1")
        p_partial = Payment(id=2, tenant_id=1, reservation_id=res_partial.id, amount=Decimal("3500.00"), method="Razorpay", status="Paid", razorpay_order_id="order_part_2", razorpay_payment_id="pay_part_2")
        p_free = Payment(id=3, tenant_id=1, reservation_id=res_free.id, amount=Decimal("3500.00"), method="Razorpay", status="Paid", razorpay_order_id="order_free_3", razorpay_payment_id="pay_free_3")
        p_hist = Payment(id=4, tenant_id=1, reservation_id=res_hist.id, amount=Decimal("7000.00"), method="Razorpay", status="Partially Refunded", refunded_amount=Decimal("3500.00"), razorpay_order_id="order_hist_4", razorpay_payment_id="pay_hist_4")
        p_t2 = Payment(id=5, tenant_id=2, reservation_id=res_t2.id, amount=Decimal("5000.00"), method="Razorpay", status="Paid", razorpay_order_id="order_t2_5", razorpay_payment_id="pay_t2_5")
        db.add_all([p_zero, p_partial, p_free, p_hist, p_t2])
        db.flush()

        db.add_all([
            RefundTransaction(
                refund_id="RFND-DONE01", tenant_id=1, reservation_id=res_hist.id, payment_id=p_hist.id,
                razorpay_payment_id="pay_hist_4", razorpay_refund_id="rfnd_done_1",
                original_amount=Decimal("7000.00"), cancellation_charges=Decimal("0.00"),
                eligible_amount=Decimal("7000.00"), refund_amount=Decimal("3500.00"),
                currency="INR", refund_type="PARTIAL", refund_reason="First installment",
                refund_status="PROCESSED", gateway_mode="TEST", initiated_by_email="admin@hotel1.com",
            ),
            RefundTransaction(
                refund_id="RFND-PEND02", tenant_id=1, reservation_id=res_hist.id, payment_id=p_hist.id,
                razorpay_payment_id="pay_hist_4", razorpay_refund_id="rfnd_pend_2",
                original_amount=Decimal("7000.00"), cancellation_charges=Decimal("0.00"),
                eligible_amount=Decimal("7000.00"), refund_amount=Decimal("3500.00"),
                currency="INR", refund_type="PARTIAL", refund_reason="Second installment",
                refund_status="PENDING", gateway_mode="TEST", initiated_by_email="admin@hotel1.com",
            ),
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


def test_full_cancellation_charge_blocks_zero_refund(refund_zero_env, monkeypatch):
    client, TestingSession = refund_zero_env
    headers = _login(client, "admin@hotel1.com")

    calls = []

    def spy_create_refund(**kwargs):
        calls.append(kwargs)
        return {"id": "rfnd_should_not_happen", "status": "pending"}

    monkeypatch.setattr(razorpay_service, "create_refund", spy_create_refund)

    summary_res = client.get("/api/bookings/BK-ZERO-001/refund-summary", headers=headers)
    assert summary_res.status_code == 200, summary_res.text
    summary = summary_res.json()
    assert summary["original_paid_amount"] == 3500.0
    assert summary["cancellation_charges"] == 3500.0
    assert summary["eligible_amount"] == 0.0
    assert summary["remaining_refundable"] == 0.0
    assert summary["refund_status"] == "NOT_ELIGIBLE"
    assert summary["refunds"] == []

    # Attempt refund without explicit amount
    r1 = client.post(
        "/api/bookings/BK-ZERO-001/refund",
        headers=headers,
        json={"payment_id": 1, "reason": "Customer requested refund"},
    )
    assert r1.status_code == 400
    assert "No refund is available because the cancellation charges equal the original payment amount." in r1.json()["detail"]

    # Attempt refund with explicit amount = 0 (rejected by Pydantic gt=0 or zero-amount guard)
    r2 = client.post(
        "/api/bookings/BK-ZERO-001/refund",
        headers=headers,
        json={"payment_id": 1, "amount": 0, "reason": "Zero amount test"},
    )
    assert r2.status_code in (400, 422)

    # Attempt via legacy payment refund endpoint
    r3 = client.post(
        "/api/payments/1/refund",
        headers=headers,
        json={"amount": 0, "reason": "Zero amount payment endpoint"},
    )
    assert r3.status_code == 400

    assert len(calls) == 0
    with TestingSession() as db:
        txs = db.scalars(select(RefundTransaction).where(RefundTransaction.reservation_id == 1)).all()
        assert txs == []


def test_partial_cancellation_charge_allows_eligible_refund(refund_zero_env, monkeypatch):
    client, TestingSession = refund_zero_env
    headers = _login(client, "admin@hotel1.com")

    calls = []

    def spy_create_refund(**kwargs):
        calls.append(kwargs)
        return {"id": "rfnd_partial_1500", "status": "processed", "amount": kwargs["amount_in_paise"]}

    monkeypatch.setattr(razorpay_service, "create_refund", spy_create_refund)

    summary_res = client.get("/api/bookings/BK-PART-002/refund-summary", headers=headers)
    assert summary_res.status_code == 200
    summary = summary_res.json()
    assert summary["cancellation_charges"] == 2000.0
    assert summary["eligible_amount"] == 1500.0
    assert summary["refund_status"] == "ELIGIBLE"

    r = client.post(
        "/api/bookings/BK-PART-002/refund",
        headers=headers,
        json={"payment_id": 2, "amount": 1500, "reason": "Partial cancellation refund"},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "success"
    assert data["refund"]["refund_amount"] == 1500.0
    assert len(calls) == 1
    assert calls[0]["amount_in_paise"] == 150000


def test_no_cancellation_charge_allows_full_refund(refund_zero_env, monkeypatch):
    client, TestingSession = refund_zero_env
    headers = _login(client, "admin@hotel1.com")

    calls = []

    def spy_create_refund(**kwargs):
        calls.append(kwargs)
        return {"id": "rfnd_full_3500", "status": "processed", "amount": kwargs["amount_in_paise"]}

    monkeypatch.setattr(razorpay_service, "create_refund", spy_create_refund)

    summary_res = client.get("/api/bookings/BK-FREE-003/refund-summary", headers=headers)
    assert summary_res.status_code == 200
    summary = summary_res.json()
    assert summary["cancellation_charges"] == 0.0
    assert summary["eligible_amount"] == 3500.0
    assert summary["refund_status"] == "ELIGIBLE"

    r = client.post(
        "/api/bookings/BK-FREE-003/refund",
        headers=headers,
        json={"payment_id": 3, "amount": 3500, "reason": "Free cancellation full refund"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["refund"]["refund_amount"] == 3500.0
    assert len(calls) == 1
    assert calls[0]["amount_in_paise"] == 350000


def test_existing_pending_and_processed_refunds_and_tenant_isolation(refund_zero_env):
    client, _ = refund_zero_env
    headers_t1 = _login(client, "admin@hotel1.com")
    headers_t2 = _login(client, "admin@hotel2.com")

    res_hist = client.get("/api/bookings/BK-HIST-004/refund-summary", headers=headers_t1)
    assert res_hist.status_code == 200
    hist = res_hist.json()
    statuses = {rf["refund_status"] for rf in hist["refunds"]}
    assert statuses == {"PROCESSED", "PENDING"}

    # Tenant 2 cannot access Tenant 1 refund summary or initiate refund
    cross_summary = client.get("/api/bookings/BK-ZERO-001/refund-summary", headers=headers_t2)
    assert cross_summary.status_code in (403, 404)

    cross_refund = client.post(
        "/api/bookings/BK-PART-002/refund",
        headers=headers_t2,
        json={"payment_id": 2, "amount": 1500, "reason": "Cross tenant attempt"},
    )
    assert cross_refund.status_code in (403, 404)
