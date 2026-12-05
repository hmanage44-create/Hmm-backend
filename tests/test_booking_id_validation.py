import os
import sys
import json
from decimal import Decimal
from datetime import date, timedelta
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

os.environ["TESTING"] = "1"
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-with-at-least-32-characters-long")
os.environ["DATABASE_URL"] = "sqlite:///:memory:"

from app.main import app
from app.database.connection import Base, get_db
from app.core.config import settings
from app.core.security import hash_password
from app.models import Tenant, User, RoomType, Room, Guest, HotelSettings


@pytest.fixture()
def booking_id_env(monkeypatch):
    settings.JWT_SECRET_KEY = "test-secret-key-with-at-least-32-characters-long"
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
            HotelSettings(id=1, tenant_id=1, hotel_name="Grand Meridian Chennai"),
            HotelSettings(id=2, tenant_id=2, hotel_name="Royal Palace New Delhi"),
        ])

        u1 = User(email="admin@hotel1.com", full_name="Admin One", password_hash=hash_password("Pass@123"), role="ADMIN", hotel_id=1, tenant_id=1)
        u2 = User(email="admin@hotel2.com", full_name="Admin Two", password_hash=hash_password("Pass@123"), role="ADMIN", hotel_id=2, tenant_id=2)
        db.add_all([u1, u2])

        rt1 = RoomType(id=1, tenant_id=1, name="Deluxe Room", base_price=Decimal("3500.00"))
        rt2 = RoomType(id=2, tenant_id=2, name="Suite Room", base_price=Decimal("7000.00"))
        db.add_all([rt1, rt2])
        db.flush()

        db.add_all([
            Room(id=1, tenant_id=1, number="101", floor=1, room_type_id=rt1.id, status="vac"),
            Room(id=2, tenant_id=1, number="102", floor=1, room_type_id=rt1.id, status="vac"),
            Room(id=3, tenant_id=2, number="201", floor=2, room_type_id=rt2.id, status="vac"),
        ])

        # Existing guest without ID yet, plus Hotel 2 guest
        g_no_id = Guest(id=1, tenant_id=1, full_name="Ravi Kumar", phone="9876543210", identification_number=None)
        g_h2 = Guest(id=2, tenant_id=2, full_name="Meera Kapur", phone="9876500000", identification_number="PAN Card: ABCDE1234F")
        db.add_all([g_no_id, g_h2])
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


def test_booking_creation_and_edit_id_validation(booking_id_env):
    client, SessionCls = booking_id_env
    h1 = {"Authorization": f"Bearer {_login(client, 'admin@hotel1.com')}"}
    h2 = {"Authorization": f"Bearer {_login(client, 'admin@hotel2.com')}"}

    ci = (date.today() + timedelta(days=2)).isoformat()
    co = (date.today() + timedelta(days=4)).isoformat()

    # 1. Missing ID for new guest -> 422 "ID document and ID Number are mandatory."
    missing_id = client.post("/api/bookings", json={
        "guest": {"full_name": "Arjun Mehta", "phone": "9840123456"},
        "room_type_id": 1, "check_in": ci, "check_out": co, "source": "Direct", "status": "Confirmed"
    }, headers=h1)
    assert missing_id.status_code == 422
    assert "ID document and ID Number are mandatory" in missing_id.json()["detail"]

    # 2. Invalid Aadhaar format -> 422
    bad_aadhaar = client.post("/api/bookings", json={
        "guest": {"full_name": "Arjun Mehta", "phone": "9840123456", "identification_number": "Aadhaar Card: 12345"},
        "room_type_id": 1, "check_in": ci, "check_out": co, "source": "Direct", "status": "Confirmed"
    }, headers=h1)
    assert bad_aadhaar.status_code == 422

    # 3. Valid Aadhaar -> 201 and saved cleanly on guest + returned in /api/bookings
    ok_res = client.post("/api/bookings", json={
        "guest": {"full_name": "Arjun Mehta", "phone": "9840123456", "identification_number": "Aadhaar Card: 123456789012"},
        "room_type_id": 1, "check_in": ci, "check_out": co, "source": "Direct", "status": "Confirmed"
    }, headers=h1)
    assert ok_res.status_code == 201, ok_res.text
    bk_ref = ok_res.json()["reference"]
    assert ok_res.json()["identification_number"] == "Aadhaar Card: 123456789012"

    # 4. Existing guest_id without ID & no ID supplied -> 422 mandatory error
    no_id_existing = client.post("/api/bookings", json={
        "guest_id": 1,
        "room_type_id": 1, "check_in": (date.today() + timedelta(days=6)).isoformat(), "check_out": (date.today() + timedelta(days=8)).isoformat(),
    }, headers=h1)
    assert no_id_existing.status_code == 422
    assert "ID document and ID Number are mandatory" in no_id_existing.json()["detail"]

    # 5. Existing guest_id with valid PAN supplied -> 201 and NO duplicate guest created
    ok_existing = client.post("/api/bookings", json={
        "guest_id": 1,
        "identification_number": "PAN Card: ABCDE1234F",
        "room_type_id": 1, "check_in": (date.today() + timedelta(days=6)).isoformat(), "check_out": (date.today() + timedelta(days=8)).isoformat(),
    }, headers=h1)
    assert ok_existing.status_code == 201, ok_existing.text
    assert ok_existing.json()["identification_number"] == "PAN Card: ABCDE1234F"

    with SessionCls() as db:
        g_count = db.scalar(select(func.count(Guest.id)).where(Guest.tenant_id == 1))
        assert g_count == 2  # Ravi Kumar (updated) + Arjun Mehta (new), zero duplicates

    # 6. Edit booking with invalid/empty ID rejected (422), valid Passport ID updates cleanly (200)
    bad_edit = client.put(f"/api/bookings/{bk_ref}", json={"identification_number": ""}, headers=h1)
    assert bad_edit.status_code == 422

    ok_edit = client.put(f"/api/bookings/{bk_ref}", json={"identification_number": "Passport: A1234567"}, headers=h1)
    assert ok_edit.status_code == 200, ok_edit.text
    assert ok_edit.json()["identification_number"] == "Passport: A1234567"

    # 7. Multi-tenancy: Hotel 2 cannot create booking for Hotel 1 guest or edit Hotel 1 booking
    assert client.post("/api/bookings", json={
        "guest_id": 1, "room_type_id": 2, "check_in": ci, "check_out": co
    }, headers=h2).status_code in (403, 404)
    assert client.put(f"/api/bookings/{bk_ref}", json={"identification_number": "PAN Card: ABCDE1234F"}, headers=h2).status_code in (403, 404)
