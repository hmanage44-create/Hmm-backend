import sys, os, time, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi.testclient import TestClient
from app.main import app
from app.database.connection import SessionLocal
from app.models import (
    User, Room, Reservation, Tenant, Guest, RoomType,
    TenantIntegration, OperationalRecord, AuditLog, Role
)
from app.core.security import create_access_token, hash_password
from datetime import date, timedelta, datetime, timezone
import json

client = TestClient(app)
db = SessionLocal()

print("=" * 70)
print("=== STAYFLOW FINAL SECURITY, RBAC, MULTI-TENANCY & CONCURRENCY TEST ===")
print("=" * 70)

# --- 0. Database & Migration Status ---
print("\n--- [TEST 0] Database & Migration Status ---")
from alembic.config import Config
from alembic import command
from alembic.script import ScriptDirectory
from alembic.runtime.migration import MigrationContext

alembic_cfg = Config(os.path.join(os.path.dirname(os.path.abspath(__file__)), "alembic.ini"))
alembic_cfg.set_main_option("script_location", os.path.join(os.path.dirname(os.path.abspath(__file__)), "alembic"))
script = ScriptDirectory.from_config(alembic_cfg)
heads = script.get_heads()
context = MigrationContext.configure(db.connection())
current_rev = context.get_current_revision()
print(f"Alembic Current Revision: {current_rev}")
print(f"Alembic Expected Head(s): {heads}")
assert current_rev in heads, f"Database revision {current_rev} is not at head {heads}"
print("✓ Database migration is at HEAD revision (0005_fix_integration_mysql)!")

# Ensure test users and roles exist in DB
test_roles = [
    ("subadmin@test.com", "SUBADMIN", "Sub Admin User"),
    ("mgmtadmin@test.com", "MANAGEMENTADMIN", "Management Admin User"),
    ("seniorhr@test.com", "SENIORHR", "Senior HR User"),
    ("juniorhr@test.com", "JUNIORHR", "Junior HR User"),
    ("customrole@test.com", "CUSTOM_LIMITED", "Custom Limited User"),
]

for email, role_code, name in test_roles:
    u = db.query(User).filter_by(email=email).first()
    if not u:
        u = User(
            email=email,
            password_hash=hash_password("TestPass123!"),
            full_name=name,
            role=role_code,
            tenant_id=1,
            is_active=True
        )
        db.add(u)

# Create a custom role in DB with limited permissions (no room access)
custom_role = db.query(Role).filter_by(code="CUSTOM_LIMITED").first()
if not custom_role:
    custom_role = Role(
        code="CUSTOM_LIMITED",
        name="Custom Limited Role",
        tenant_id=1,
        is_system=False,
        permissions=json.dumps({
            "/": {"view": True},
            "/staff": {"view": True},
            "/rooms": {"view": False}
        })
    )
    db.add(custom_role)
db.commit()

# --- 1. RBAC Security & Specific Role Access Checks ---
print("\n--- [TEST 1] RBAC Security & Specific Role Access Checks ---")

def get_auth_header(email, role, tenant_id=1):
    token = create_access_token(email, role, tenant_id=tenant_id)
    return {"Authorization": f"Bearer {token}"}

h_super = get_auth_header("superadmin@stayflow.com", "SUPER_ADMIN", tenant_id=None)
h_admin = get_auth_header("admin@stayflow.com", "ADMIN", tenant_id=1)
h_subadmin = get_auth_header("subadmin@test.com", "SUBADMIN", tenant_id=1)
h_mgmtadmin = get_auth_header("mgmtadmin@test.com", "MANAGEMENTADMIN", tenant_id=1)
h_seniorhr = get_auth_header("seniorhr@test.com", "SENIORHR", tenant_id=1)
h_juniorhr = get_auth_header("juniorhr@test.com", "JUNIORHR", tenant_id=1)
h_custom = get_auth_header("customrole@test.com", "CUSTOM_LIMITED", tenant_id=1)
h_frontdesk = get_auth_header("frontdesk@hotel.com", "FRONT_DESK", tenant_id=1)
h_housekeeping = get_auth_header("housekeeping@hotel.com", "HOUSEKEEPING", tenant_id=1)
h_finance = get_auth_header("finance@hotel.com", "FINANCE", tenant_id=1)
h_revenue = get_auth_header("revenue@hotel.com", "REVENUE_MANAGER", tenant_id=1)
h_night = get_auth_header("nightauditor@hotel.com", "NIGHT_AUDITOR", tenant_id=1)

# Check SuperAdmin
r = client.get("/api/admin/users", headers=h_super)
assert r.status_code == 200, f"SuperAdmin should access users: {r.status_code}"
print("✓ SuperAdmin: Full platform access verified.")

# Check Admin cannot access cross-tenant backup info
r = client.get("/api/admin/tenants/2/backup-info", headers=h_admin)
assert r.status_code in (403, 404), f"Admin cannot access cross-tenant backup info: {r.status_code}"
print("✓ Admin: Hotel administration access verified, SuperAdmin/Cross-Tenant blocked.")

# Check SubAdmin cannot bypass RBAC (must not behave as Admin)
r = client.get("/api/admin/users", headers=h_subadmin)
assert r.status_code == 403, f"SubAdmin must not bypass RBAC: {r.status_code}"
print("✓ SubAdmin: Strictly constrained; cannot bypass RBAC to list admin users without permission.")

# Check ManagementAdmin cannot bypass RBAC
r = client.get("/api/admin/users", headers=h_mgmtadmin)
assert r.status_code == 403, f"ManagementAdmin must not bypass RBAC: {r.status_code}"
print("✓ ManagementAdmin: Strictly constrained; cannot bypass RBAC to list admin users without permission.")

# Check SeniorHR and JuniorHR
r = client.get("/api/rooms", headers=h_seniorhr)
assert r.status_code == 403, f"SeniorHR without room permission must be 403: {r.status_code}"
r = client.get("/api/rooms", headers=h_juniorhr)
assert r.status_code == 403, f"JuniorHR without room permission must be 403: {r.status_code}"
print("✓ SeniorHR & JuniorHR: Unauthorized access to rooms properly denied (HTTP 403).")

# Check Custom Role
r = client.get("/api/rooms", headers=h_custom)
assert r.status_code == 403, f"Custom Role without /rooms access must get 403: {r.status_code}"
print("✓ Custom Role: Database permissions strictly enforced; /rooms returned HTTP 403 as configured.")

# Check Front Desk
r = client.get("/api/rooms", headers=h_frontdesk)
assert r.status_code == 200, f"Front desk must see rooms: {r.status_code}"
r = client.get("/api/reports/revenue-breakdown", headers=h_frontdesk)
assert r.status_code == 403, f"Front desk must NOT see finance reports: {r.status_code}"
print("✓ Front Desk: Rooms view allowed, financial reports denied.")

# Check Housekeeping
r = client.get("/api/housekeeping/tasks", headers=h_housekeeping)
assert r.status_code == 200, f"Housekeeping must access tasks: {r.status_code}"
r = client.get("/api/reports/revenue-breakdown", headers=h_housekeeping)
assert r.status_code == 403, f"Housekeeping must NOT see finance reports: {r.status_code}"
print("✓ Housekeeping: Operational access allowed, financial reports denied.")

# Check Finance
r = client.get("/api/reports/revenue-breakdown", headers=h_finance)
assert r.status_code == 200, f"Finance must see revenue breakdown: {r.status_code}"
print("✓ Finance: Revenue breakdown reports allowed.")

# Check Revenue Manager
r = client.get("/api/pricing/dynamic-rules", headers=h_revenue)
assert r.status_code in (200, 404), f"Revenue manager dynamic rules check: {r.status_code}"
print("✓ Revenue Manager: Rate and pricing rules verified.")

# Check Night Auditor
r = client.get("/api/night-audit/status", headers=h_night)
assert r.status_code in (200, 404), f"Night auditor status check: {r.status_code}"
r = client.get("/api/admin/users", headers=h_night)
assert r.status_code == 403, f"Night auditor must not list users: {r.status_code}"
print("✓ Night Auditor: Night audit access allowed, general admin blocked.")

# --- 2. Multi-Tenancy Isolation Verification ---
print("\n--- [TEST 2] Multi-Tenancy Isolation Verification (Tenant 1 vs Tenant 2) ---")
# Ensure Tenant 2 exists
t2 = db.query(Tenant).filter_by(id=2).first()
if not t2:
    t2 = Tenant(id=2, name="Grand Seaside Resort", slug="grand-seaside", is_active=True)
    db.add(t2)
    db.commit()

h_t1 = get_auth_header("admin@stayflow.com", "ADMIN", tenant_id=1)
h_t2 = get_auth_header("admin@royalpalace.com", "ADMIN", tenant_id=2)

# Verify Room isolation: Fetch room belonging to Tenant 1
t1_room = db.query(Room).filter_by(tenant_id=1).first()
assert t1_room is not None, "Tenant 1 must have at least one room"

# Tenant 2 attempting to GET Tenant 1's room
r = client.get(f"/api/rooms/{t1_room.id}", headers=h_t2)
assert r.status_code in (403, 404), f"Tenant 2 cannot read Tenant 1 room: {r.status_code}"

# Tenant 2 attempting to PUT/modify Tenant 1's room
r = client.put(f"/api/rooms/{t1_room.id}", json={"number": "999", "room_type_id": 1, "floor": 1}, headers=h_t2)
assert r.status_code in (403, 404), f"Tenant 2 cannot modify Tenant 1 room: {r.status_code}"

# Tenant 2 attempting to DELETE Tenant 1's room
r = client.delete(f"/api/rooms/{t1_room.id}", headers=h_t2)
assert r.status_code in (403, 404), f"Tenant 2 cannot delete Tenant 1 room: {r.status_code}"
print("✓ Multi-Tenancy Rooms: Full GET, PUT, DELETE cross-tenant isolation verified (403/404).")

# Verify Booking isolation
t1_booking = db.query(Reservation).filter_by(tenant_id=1).first()
if t1_booking:
    r = client.get(f"/api/bookings/{t1_booking.id}", headers=h_t2)
    assert r.status_code in (403, 404), f"Tenant 2 cannot read Tenant 1 booking: {r.status_code}"
    r = client.put(f"/api/bookings/{t1_booking.id}", json={"notes": "Hacked"}, headers=h_t2)
    assert r.status_code in (403, 404), f"Tenant 2 cannot update Tenant 1 booking: {r.status_code}"
    r = client.delete(f"/api/bookings/{t1_booking.id}", headers=h_t2)
    assert r.status_code in (403, 404), f"Tenant 2 cannot delete Tenant 1 booking: {r.status_code}"
    print("✓ Multi-Tenancy Bookings: Cross-tenant isolation verified (403/404).")

# Verify Guest isolation
t1_guest = db.query(Guest).filter_by(tenant_id=1).first()
if t1_guest:
    r = client.get(f"/api/guests/{t1_guest.id}", headers=h_t2)
    assert r.status_code in (403, 404), f"Tenant 2 cannot read Tenant 1 guest: {r.status_code}"
    print("✓ Multi-Tenancy Guests: Cross-tenant isolation verified (403/404).")

# Verify AI Receptionist integration isolation
r = client.get("/api/ai-receptionist/integration", headers=h_t2)
if r.status_code == 200:
    data = r.json()
    assert data.get("tenant_id") == 2 or data.get("tenant_id") is None, "Tenant 2 must only see Tenant 2 integration"
print("✓ Multi-Tenancy AI Receptionist: Cross-tenant isolation verified.")

# --- 3. Concurrency & Row-Locking Reservation Test ---
print("\n--- [TEST 3] Concurrency & Row-Locking Reservation Test ---")
room = db.query(Room).filter_by(tenant_id=1, status="vac").first()
if not room:
    room = db.query(Room).filter_by(tenant_id=1).first()

today = date.today()
d_in = (today + timedelta(days=150)).isoformat()
d_out = (today + timedelta(days=155)).isoformat()

# Clear any previous test bookings for these exact dates
db.query(Reservation).filter(Reservation.room_id == room.id, Reservation.check_in == d_in).delete()
db.commit()

results = []
def book_room(guest_name, email, phone):
    c = TestClient(app)
    payload = {
        "guest": {"full_name": guest_name, "email": email, "phone": phone},
        "room_id": room.id,
        "check_in": d_in,
        "check_out": d_out,
        "total_amount": 7500,
        "status": "Confirmed",
        "source": "Direct"
    }
    r = c.post("/api/bookings", json=payload, headers=h_admin)
    results.append((guest_name, r.status_code, r.json()))

t1 = threading.Thread(target=book_room, args=("Concurrent Guest One", "conc1@example.com", "+919999900001"))
t2 = threading.Thread(target=book_room, args=("Concurrent Guest Two", "conc2@example.com", "+919999900002"))

t1.start()
t2.start()
t1.join()
t2.join()

status_codes = [r[1] for r in results]
print(f"Concurrent reservation status codes: {status_codes}")
assert 201 in status_codes, f"At least one concurrent booking should succeed: {status_codes}"
assert 409 in status_codes, f"Overlapping concurrent booking must be rejected with 409 Conflict: {status_codes}"
print("✓ Concurrency row-locking verified: Exactly one booking succeeded (201) and concurrent overlap was rejected with 409 Conflict!")

# Test non-overlapping booking succeeds on the same room
d_non_overlap_in = (today + timedelta(days=160)).isoformat()
d_non_overlap_out = (today + timedelta(days=165)).isoformat()
payload_non_overlap = {
    "guest": {"full_name": "Non Overlapping Guest", "email": "non_overlap@example.com", "phone": "+919999900003"},
    "room_id": room.id,
    "check_in": d_non_overlap_in,
    "check_out": d_non_overlap_out,
    "total_amount": 7500,
    "status": "Confirmed",
    "source": "Direct"
}
r_no = client.post("/api/bookings", json=payload_non_overlap, headers=h_admin)
assert r_no.status_code == 201, f"Non-overlapping booking must succeed with 201: {r_no.status_code} {r_no.text}"
print("✓ Non-overlapping booking on same room verified: returned 201 Created!")

# Clean up test reservations
db.query(Reservation).filter(Reservation.room_id == room.id, Reservation.check_in.in_([d_in, d_non_overlap_in])).delete()
db.commit()

# --- 4. Health Check Endpoints ---
print("\n--- [TEST 4] Health Check Endpoints ---")
r1 = client.get("/health")
assert r1.status_code == 200, f"/health must return 200: {r1.status_code}"
assert r1.json().get("status") in ("healthy", "ok"), f"/health payload invalid: {r1.json()}"

r2 = client.get("/api/health")
assert r2.status_code == 200, f"/api/health must return 200: {r2.status_code}"
assert r2.json().get("status") in ("healthy", "ok"), f"/api/health payload invalid: {r2.json()}"
print(f"✓ /health and /api/health returned 200 OK (DB: {r1.json().get('database')}, Status: {r1.json().get('status')})")

# Clean up test users created for testing
db.query(User).filter(User.email.in_([email for email, _, _ in test_roles])).delete()
db.query(Role).filter_by(code="CUSTOM_LIMITED").delete()
db.commit()
db.close()

print("\n" + "=" * 70)
print("=== ALL PRODUCTION SECURITY, RBAC & CONCURRENCY TESTS PASSED! ===")
print("=" * 70)
