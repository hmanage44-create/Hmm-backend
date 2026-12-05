import os
import sys
from decimal import Decimal
from datetime import date, timedelta
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

os.environ["TESTING"] = "1"
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-with-at-least-32-characters-long")
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["RAZORPAY_MODE"] = "test"
os.environ["RAZORPAY_KEY_ID"] = "rzp_test_stayflow2026mock"
os.environ["RAZORPAY_KEY_SECRET"] = "stayflow_rzp_test_secret_mock_2026"

from app.main import app
from app.database.connection import Base, get_db
from app.core.config import settings
from app.core.security import hash_password
from app.models import Tenant, User, RoomType, Room, Guest, Reservation, HotelSettings


@pytest.fixture()
def edit_env(monkeypatch):
    settings.JWT_SECRET_KEY = "test-secret-key-with-at-least-32-characters-long"
    test_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr("app.database.connection.SessionLocal", TestingSession)
    monkeypatch.setattr("app.database.connection.engine", test_engine)
    monkeypatch.setattr("app.main.engine", test_engine)
    monkeypatch.setattr("app.main.init_db_with_retry", lambda *args, **kwargs: None)
    Base.metadata.create_all(bind=test_engine)

    ci = date.today() + timedelta(days=5)
    co = date.today() + timedelta(days=7)

    with TestingSession() as db:
        t1 = Tenant(id=1, name="Grand Meridian Chennai", slug="grand-meridian", code="HOTEL-001", is_active=True, status="Active")
        t2 = Tenant(id=2, name="Royal Palace New Delhi", slug="royal-palace", code="HOTEL-002", is_active=True, status="Active")
        db.add_all([t1, t2])
        db.flush()

        db.add_all([
            HotelSettings(id=1, tenant_id=1, hotel_name="Grand Meridian Chennai"),
            HotelSettings(id=2, tenant_id=2, hotel_name="Royal Palace New Delhi"),
        ])

        a1 = User(email="admin1@stayflow.test", full_name="Admin 1", password_hash=hash_password("Pass@123"), role="ADMIN", hotel_id=1, tenant_id=1)
        a2 = User(email="admin2@stayflow.test", full_name="Admin 2", password_hash=hash_password("Pass@123"), role="ADMIN", hotel_id=2, tenant_id=2)
        db.add_all([a1, a2])

        rt1 = RoomType(id=1, tenant_id=1, name="Standard Room", base_price=Decimal("2000.00"))
        rt2 = RoomType(id=2, tenant_id=2, name="Standard Room", base_price=Decimal("2500.00"))
        db.add_all([rt1, rt2])
        db.flush()

        # Both hotels have Room "101"; Hotel 1 also has Room "102" & "103"
        rm1_101 = Room(id=1, tenant_id=1, number="101", floor=1, room_type_id=rt1.id, status="vac")
        rm1_102 = Room(id=2, tenant_id=1, number="102", floor=1, room_type_id=rt1.id, status="vac")
        rm1_103 = Room(id=3, tenant_id=1, number="103", floor=1, room_type_id=rt1.id, status="vac")
        rm2_101 = Room(id=4, tenant_id=2, number="101", floor=1, room_type_id=rt2.id, status="vac")
        db.add_all([rm1_101, rm1_102, rm1_103, rm2_101])
        db.flush()

        g1 = Guest(id=1, tenant_id=1, full_name="Vikram Malhotra", email="vikram@example.com", phone="9876543210")
        g2 = Guest(id=2, tenant_id=2, full_name="Rohan Verma", email="rohan@example.com", phone="9876543211")
        db.add_all([g1, g2])
        db.flush()

        # Reproduces exact BK-PROV-1795608545 overlap scenario on Room 101
        r_active_holder = Reservation(
            id=1, tenant_id=1, reference="BK-PROV-ACTIVE", guest_id=g1.id, room_id=rm1_101.id,
            source="Direct", check_in=ci, check_out=co, status="Confirmed", total_amount=Decimal("5000.00")
        )
        r_target_cancel = Reservation(
            id=2, tenant_id=1, reference="BK-PROV-1795608545", guest_id=g1.id, room_id=rm1_101.id,
            source="Direct", check_in=ci, check_out=co, status="Confirmed", total_amount=Decimal("5000.00")
        )
        r_already_cancelled = Reservation(
            id=3, tenant_id=1, reference="BK-CANC-EXISTING", guest_id=g1.id, room_id=rm1_101.id,
            source="Direct", check_in=ci, check_out=co, status="Cancelled", total_amount=Decimal("5000.00"),
            cancellation_reason="Change of plan"
        )
        # Room 102 only has a Cancelled reservation -> must NOT block new/edited active bookings
        r_canc_102 = Reservation(
            id=4, tenant_id=1, reference="BK-CANC-102", guest_id=g1.id, room_id=rm1_102.id,
            source="Direct", check_in=ci, check_out=co, status="Cancelled", total_amount=Decimal("4000.00")
        )
        # Room 103 has an active booking on [co, co+2] so boundary [ci, co] ends right when it starts
        r_adj_103 = Reservation(
            id=5, tenant_id=1, reference="BK-ADJ-103", guest_id=g1.id, room_id=rm1_103.id,
            source="Direct", check_in=co, check_out=co + timedelta(days=2), status="Confirmed", total_amount=Decimal("4000.00")
        )
        # Hotel 2 Room 101 active booking on exact same dates [ci, co]
        r_h2_101 = Reservation(
            id=6, tenant_id=2, reference="BK-H2-101", guest_id=g2.id, room_id=rm2_101.id,
            source="Direct", check_in=ci, check_out=co, status="Confirmed", total_amount=Decimal("5000.00")
        )
        db.add_all([r_active_holder, r_target_cancel, r_already_cancelled, r_canc_102, r_adj_103, r_h2_101])
        db.commit()

    def override_get_db():
        with TestingSession() as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client, ci, co
    app.dependency_overrides.clear()


def _login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": "Pass@123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_reservation_overlap_edit_scenarios(edit_env):
    client, ci, co = edit_env
    h1 = _login(client, "admin1@stayflow.test")

    # 1. Cancel BK-PROV-1795608545 even though BK-PROV-ACTIVE occupies Room 101 on same dates
    res_cancel = client.put("/api/bookings/BK-PROV-1795608545", json={
        "room_id": 1,
        "check_in": ci.isoformat(),
        "check_out": co.isoformat(),
        "total_amount": 5000,
        "status": "Cancelled",
        "cancellation_reason": "Guest requested cancellation"
    }, headers=h1)
    assert res_cancel.status_code == 200, res_cancel.text
    assert res_cancel.json()["st"] == "Cancelled"
    assert res_cancel.json()["cancellation_reason"] == "Guest requested cancellation"

    # 2. Edit an already-Cancelled reservation without hitting overlap from BK-PROV-ACTIVE
    res_edit_canc = client.put("/api/bookings/BK-CANC-EXISTING", json={
        "room_id": 1,
        "check_in": ci.isoformat(),
        "check_out": co.isoformat(),
        "total_amount": 4800,
        "status": "Cancelled",
        "cancellation_reason": "Personal reasons"
    }, headers=h1)
    assert res_edit_canc.status_code == 200, res_edit_canc.text
    assert res_edit_canc.json()["amt"] == 4800.0
    assert res_edit_canc.json()["cancellation_reason"] == "Personal reasons"

    # 3. Edit an active reservation without changing its room (self-exclusion verified!)
    res_self = client.put("/api/bookings/BK-PROV-ACTIVE", json={
        "room_id": 1,
        "check_in": ci.isoformat(),
        "check_out": co.isoformat(),
        "total_amount": 5200,
        "status": "Confirmed",
        "num_guests": 2
    }, headers=h1)
    assert res_self.status_code == 200, res_self.text
    assert res_self.json()["amt"] == 5200.0
    assert res_self.json()["num_guests"] == 2

    # 4. Cancelled booking BK-CANC-102 on Room 102 must NOT block reactivating/allocating Room 102
    res_move_102 = client.put("/api/bookings/BK-PROV-1795608545", json={
        "room_id": 2,
        "check_in": ci.isoformat(),
        "check_out": co.isoformat(),
        "status": "Confirmed",
        "cancellation_reason": ""
    }, headers=h1)
    assert res_move_102.status_code == 200, res_move_102.text
    assert res_move_102.json()["room_id"] == 2
    assert res_move_102.json()["cancellation_reason"] is None

    # 5. Check-in / Check-out boundary: Room 103 has active booking [co, co+2], so [ci, co] must SUCCEED
    res_boundary = client.put("/api/bookings/BK-PROV-1795608545", json={
        "room_id": 3,
        "check_in": ci.isoformat(),
        "check_out": co.isoformat(),
        "status": "Confirmed"
    }, headers=h1)
    assert res_boundary.status_code == 200, res_boundary.text
    assert res_boundary.json()["room_id"] == 3

    # 6. Genuine overlapping conflict: moving BK-PROV-1795608545 back onto occupied Room 101 must return 409
    res_conflict = client.put("/api/bookings/BK-PROV-1795608545", json={
        "room_id": 1,
        "check_in": ci.isoformat(),
        "check_out": co.isoformat(),
        "status": "Confirmed"
    }, headers=h1)
    assert res_conflict.status_code == 409
    assert "overlapping reservation" in res_conflict.json()["detail"].lower()


def test_cancellation_reason_validation(edit_env):
    client, ci, co = edit_env
    h1 = _login(client, "admin1@stayflow.test")

    # Valid alphabetic + space values (including leading/trailing & multiple spaces normalized)
    valid_cases = [
        ("Change of plan", "Change of plan"),
        ("Guest requested cancellation", "Guest requested cancellation"),
        ("Personal reasons", "Personal reasons"),
        ("No Show", "No Show"),
        ("   Travel    plan   changed   ", "Travel plan changed"),
        ("", None),
        ("   ", None),
    ]
    for raw_val, expected in valid_cases:
        res = client.put("/api/bookings/BK-CANC-EXISTING", json={
            "status": "Cancelled",
            "cancellation_reason": raw_val
        }, headers=h1)
        assert res.status_code == 200, f"Failed for valid reason {raw_val!r}: {res.text}"
        assert res.json()["cancellation_reason"] == expected

    # Invalid values must return 422 with clear validation message
    invalid_cases = ["12345", "Reason123", "@#$%", "Reason!", "Change_of_plan", "No-Show", "Bad99!"]
    for bad_val in invalid_cases:
        res = client.put("/api/bookings/BK-CANC-EXISTING", json={
            "status": "Cancelled",
            "cancellation_reason": bad_val
        }, headers=h1)
        assert res.status_code == 422, f"Expected 422 for invalid reason {bad_val!r}, got {res.status_code}"
        assert res.json()["detail"] == "Only alphabetic characters and spaces are allowed."

        # Status endpoint must also enforce backend validation
        res_st = client.patch("/api/bookings/BK-PROV-1795608545/status", json={
            "status": "Cancelled",
            "cancellation_reason": bad_val
        }, headers=h1)
        assert res_st.status_code == 422


def test_multi_tenant_reservation_edit_and_overlap_isolation(edit_env):
    client, ci, co = edit_env
    h1 = _login(client, "admin1@stayflow.test")
    h2 = _login(client, "admin2@stayflow.test")

    # Cancel duplicate BK-PROV-1795608545 so Hotel 1 Room "101" has 1 active + cancelled bookings on [ci, co]
    c_dup = client.put("/api/bookings/BK-PROV-1795608545", json={"status": "Cancelled"}, headers=h1)
    assert c_dup.status_code == 200, c_dup.text

    # Hotel 1 & Hotel 2 both have Room "101" active on [ci, co] -> each can edit its own without conflict
    e1 = client.put("/api/bookings/BK-PROV-ACTIVE", json={
        "room_id": 1, "check_in": ci.isoformat(), "check_out": co.isoformat(), "total_amount": 5500, "status": "Confirmed"
    }, headers=h1)
    assert e1.status_code == 200, e1.text

    e2 = client.put("/api/bookings/BK-H2-101", json={
        "room_id": 4, "check_in": ci.isoformat(), "check_out": co.isoformat(), "total_amount": 6000, "status": "Confirmed"
    }, headers=h2)
    assert e2.status_code == 200, e2.text

    # Cross-tenant reservation edit blocked
    assert client.put("/api/bookings/BK-H2-101", json={"total_amount": 100}, headers=h1).status_code in (403, 404)
    assert client.put("/api/bookings/BK-PROV-ACTIVE", json={"total_amount": 100}, headers=h2).status_code in (403, 404)

    # Cross-tenant room assignment blocked
    cross_rm = client.put("/api/bookings/BK-PROV-ACTIVE", json={"room_id": 4}, headers=h1)
    assert cross_rm.status_code in (403, 404)
