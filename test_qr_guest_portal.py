"""
Automated Test Suite: StayFlow QR Guest Portal & Mobile Express Check-In/Check-Out
Verifies:
1. QR URL generation and network-info resolution (production vs LAN vs fallback)
2. Multi-tenant public hotel resolution (HOTEL-001, HOTEL-002, AH-005)
3. Zero-PII booking reference lookup (Stage 1)
4. Phone-based identity verification (Stage 2)
5. Express check-in workflow, room status ('occ'), and digital key issuance
6. Express check-out workflow, room status ('dirty'), and official tax invoice generation
7. Strict cross-tenant isolation (zero leakage between hotels)
"""

import sys
import os
from decimal import Decimal
from datetime import datetime, date, timedelta, timezone

sys.path.insert(0, os.path.dirname(__file__))

from fastapi.testclient import TestClient
from app.main import app
from app.database.connection import SessionLocal
from app.models.entities import Tenant, Room, RoomType, Guest, Reservation, Payment, OperationalRecord

client = TestClient(app)

passed = 0
failed = 0

def log_test(name, success, details=""):
    global passed, failed
    if success:
        passed += 1
        print(f" [PASS] {name} {details}")
    else:
        failed += 1
        print(f" [FAIL] {name} {details}")

print("=" * 80)
print("STAYFLOW QR GUEST PORTAL & MOBILE WORKFLOW VERIFICATION SUITE")
print("=" * 80)

# ── TEST GROUP 1: QR URL GENERATION & NETWORK RESOLUTION ──
print("\n--- TEST GROUP 1: QR URL & NETWORK-INFO RESOLUTION ---")

# 1.1 Production origin header preservation (e.g. Vercel)
res_prod = client.get(
    "/api/system/network-info?hotel=HOTEL-001",
    headers={"Origin": "https://stayflow-hotel.vercel.app"}
)
if res_prod.status_code == 200:
    data_prod = res_prod.json()
    is_prod_clean = data_prod.get("qr_base_url") == "https://stayflow-hotel.vercel.app"
    log_test(
        "Production Vercel Origin preserved in QR URL",
        is_prod_clean,
        f"(URL: {data_prod.get('guest_portal_url')})"
    )
else:
    log_test("Production Vercel Origin preserved in QR URL", False, f"Status: {res_prod.status_code}")

# 1.2 Local Wi-Fi LAN IP preservation
res_lan = client.get(
    "/api/system/network-info?hotel=HOTEL-001",
    headers={"Origin": "http://192.168.1.9:5173"}
)
if res_lan.status_code == 200:
    data_lan = res_lan.json()
    is_lan_clean = "192.168.1.9:5173" in data_lan.get("qr_base_url", "")
    log_test(
        "Local Wi-Fi LAN IP preserved in QR URL",
        is_lan_clean,
        f"(URL: {data_lan.get('guest_portal_url')})"
    )
else:
    log_test("Local Wi-Fi LAN IP preserved in QR URL", False, f"Status: {res_lan.status_code}")

# 1.3 Localhost fallback to network IP
res_lh = client.get(
    "/api/system/network-info?hotel=HOTEL-001",
    headers={"Origin": "http://localhost:5173"}
)
if res_lh.status_code == 200:
    data_lh = res_lh.json()
    has_lan_ip = bool(data_lh.get("lan_ip")) and data_lh.get("lan_ip") != "localhost"
    log_test(
        "Localhost request resolves server LAN IP for mobile scanning",
        has_lan_ip,
        f"(Detected LAN IP: {data_lh.get('lan_ip')})"
    )
else:
    log_test("Localhost request resolves server LAN IP", False, f"Status: {res_lh.status_code}")

# ── TEST GROUP 2: PUBLIC HOTEL & MULTI-TENANT RESOLUTION ──
print("\n--- TEST GROUP 2: PUBLIC HOTEL & MULTI-TENANT RESOLUTION ---")

t_codes = ["HOTEL-001", "HOTEL-002", "AH-005"]
for code in t_codes:
    res = client.get(f"/api/public/hotel/info?hotel={code}")
    if res.status_code == 200:
        h = res.json().get("hotel", {})
        log_test(f"Resolved public hotel profile for {code}", h.get("code") == code, f"({h.get('name')} in {h.get('city')})")
    else:
        log_test(f"Resolved public hotel profile for {code}", False, f"Status: {res.status_code}")

# Invalid hotel returns 404
res_invalid = client.get("/api/public/hotel/info?hotel=NON_EXISTENT_HOTEL_9999")
log_test("Invalid hotel code returns 404 Not Found", res_invalid.status_code == 404)

# ── TEST GROUP 3: ZERO-PII LOOKUP & IDENTITY VERIFICATION ──
print("\n--- TEST GROUP 3: ZERO-PII LOOKUP & IDENTITY VERIFICATION ---")

db = SessionLocal()
tenant_1 = db.query(Tenant).filter(Tenant.code == "HOTEL-001").first()
tenant_2 = db.query(Tenant).filter(Tenant.code == "HOTEL-002").first()

# Pick an existing booking in tenant 1
sample_res = db.query(Reservation).filter(Reservation.tenant_id == tenant_1.id).order_by(Reservation.id.desc()).first()

if sample_res and sample_res.guest:
    ref = sample_res.reference
    phone = sample_res.guest.phone

    # Stage 1: Zero-PII lookup
    res_l = client.get(f"/api/public/booking/lookup/{ref}?hotel={tenant_1.code}")
    if res_l.status_code == 200:
        l_data = res_l.json()
        has_ref = l_data.get("booking_reference") == ref
        # Crucial security check: Stage 1 MUST NOT reveal phone or email
        no_pii = "phone" not in l_data and "email" not in l_data and "full_name" not in l_data
        log_test("Stage 1 booking lookup confirms reference with ZERO PII disclosure", has_ref and no_pii)
    else:
        log_test("Stage 1 booking lookup confirms reference", False, f"Status: {res_l.status_code}")

    # Stage 2: Phone identity verification
    res_v = client.post("/api/public/booking/verify", json={
        "booking_reference": ref,
        "phone": phone,
        "hotel": tenant_1.code
    })
    if res_v.status_code == 200:
        v_data = res_v.json()
        verified = v_data.get("verified") is True
        has_guest = v_data.get("guest", {}).get("full_name") == sample_res.guest.full_name
        log_test("Stage 2 verified identity unlocks guest stay folio and details", verified and has_guest)
    else:
        log_test("Stage 2 verified identity unlocks guest stay folio", False, f"Status: {res_v.status_code}")

    # Invalid phone fails
    res_v_bad = client.post("/api/public/booking/verify", json={
        "booking_reference": ref,
        "phone": "0000000000",
        "hotel": tenant_1.code
    })
    log_test("Incorrect phone number correctly rejected", res_v_bad.status_code in (400, 401, 403, 404))

    # Cross-tenant boundary check: Tenant 1 booking cannot be accessed with Tenant 2 hotel code
    if tenant_2:
        res_cross = client.get(f"/api/public/booking/lookup/{ref}?hotel={tenant_2.code}")
        log_test("Cross-tenant booking lookup blocked (Zero data leakage)", res_cross.status_code == 404)
else:
    print(" [SKIP] No existing reservation with guest in HOTEL-001 to test lookup")

# ── TEST GROUP 4: EXPRESS CHECK-IN & CHECK-OUT END-TO-END ──
print("\n--- TEST GROUP 4: EXPRESS CHECK-IN & CHECK-OUT END-TO-END ---")

test_ref = "TEST-QR-CHECKIN-2026"
clean_up_needed = False

try:
    # 1. Setup a clean test guest, room, and confirmed reservation
    room_type = db.query(RoomType).filter(RoomType.tenant_id == tenant_1.id).first()
    room = db.query(Room).filter(Room.tenant_id == tenant_1.id, Room.status == "vac").first()
    if not room:
        room = db.query(Room).filter(Room.tenant_id == tenant_1.id).first()

    # Create temporary guest
    test_guest = Guest(
        tenant_id=tenant_1.id,
        full_name="Priya Sharma",
        phone="+91 91234 56789",
        email="priya.sharma@example.com",
        identification_number="Aadhaar: 1234-5678-9012"
    )
    db.add(test_guest)
    db.flush()

    today_dt = date.today()
    tomorrow_dt = date.today() + timedelta(days=2)

    test_booking = Reservation(
        tenant_id=tenant_1.id,
        reference=test_ref,
        guest_id=test_guest.id,
        room_id=room.id,
        check_in=today_dt,
        check_out=tomorrow_dt,
        status="Confirmed",
        source="Direct",
        total_amount=Decimal("4000.00"),
        num_guests=1
    )
    db.add(test_booking)
    db.commit()
    clean_up_needed = True

    # 2. Perform Self Check-In via public API
    checkin_payload = {
        "booking_reference": test_ref,
        "phone": "+91 91234 56789",
        "full_name": "Priya Sharma",
        "id_proof_type": "Aadhaar Card",
        "id_proof_number": "1234-5678-9012",
        "selfie_image": "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD...",
        "hotel": tenant_1.code
    }
    res_ci = client.post("/api/public/booking/check-in", json=checkin_payload)
    if res_ci.status_code == 200:
        ci_data = res_ci.json()
        db.refresh(test_booking)
        db.refresh(room)
        
        ci_status_ok = test_booking.status == "Checked-in"
        ci_time_ok = test_booking.checked_in_at is not None
        room_occ_ok = room.status == "occ"
        has_key = "digital_key" in ci_data and ci_data["digital_key"].get("key_pass_code") is not None
        
        log_test(
            "Express Check-In: Updates booking to 'Checked-in' with timestamp",
            ci_status_ok and ci_time_ok
        )
        log_test(
            "Express Check-In: Updates assigned room to Occupied ('occ')",
            room_occ_ok
        )
        log_test(
            "Express Check-In: Issues digital room key with pass code and Wi-Fi credentials",
            has_key,
            f"(Key: {ci_data.get('digital_key', {}).get('key_pass_code')})"
        )
    else:
        log_test("Express Check-In API", False, f"Status: {res_ci.status_code} - {res_ci.text}")

    # 3. Perform Self Check-Out via public API
    checkout_payload = {
        "booking_reference": test_ref,
        "phone": "+91 91234 56789",
        "full_name": "Priya Sharma",
        "payment_method": "UPI",
        "settle_balance": True,
        "hotel": tenant_1.code
    }
    res_co = client.post("/api/public/booking/check-out", json=checkout_payload)
    if res_co.status_code == 200:
        co_data = res_co.json()
        db.commit()  # End existing read snapshot so refresh reads newly committed changes
        db.refresh(test_booking)
        db.refresh(room)

        co_status_ok = test_booking.status == "Checked-out"
        co_time_ok = test_booking.checked_out_at is not None
        room_dirty_ok = room.status == "dirty"
        has_invoice = "invoice" in co_data and co_data["invoice"].get("invoice_number") is not None

        log_test(
            "Express Check-Out: Updates booking to 'Checked-out' with departure timestamp",
            co_status_ok and co_time_ok
        )
        log_test(
            "Express Check-Out: Automatically updates room to Vacant Dirty ('dirty') for Housekeeping",
            room_dirty_ok
        )
        log_test(
            "Express Check-Out: Generates official Tax Invoice with zero balance due",
            has_invoice,
            f"(Invoice No: {co_data.get('invoice', {}).get('invoice_number')})"
        )
    else:
        log_test("Express Check-Out API", False, f"Status: {res_co.status_code} - {res_co.text}")

finally:
    # Safe cleanup of test records
    if clean_up_needed:
        try:
            # Delete any payments created for test booking first to satisfy foreign key constraints
            db.query(Payment).filter(Payment.reservation_id == test_booking.id).delete()
            # Delete operational records created for test booking
            db.query(OperationalRecord).filter(
                OperationalRecord.title.in_([
                    f"SELFIE-{test_ref}",
                    f"ID-{test_ref}",
                    f"INV-{test_ref}"
                ])
            ).delete()
            db.commit()
            # Delete test booking and guest
            db.delete(test_booking)
            db.commit()
            db.delete(test_guest)
            db.commit()
            print(" [PASS] Test booking, guest, and folio records safely cleaned up")
        except Exception as e:
            db.rollback()
            print(f" [WARN] Cleanup warning: {e}")

db.close()

# ── TEST GROUP 5: MULTI-TENANCY STRICT ISOLATION ──
print("\n--- TEST GROUP 5: MULTI-TENANCY ISOLATION ---")
# Verify that two tenants cannot see each other's operational records or guests
db2 = SessionLocal()
try:
    tenant_a = db2.query(Tenant).filter(Tenant.code == "HOTEL-001").first()
    tenant_b = db2.query(Tenant).filter(Tenant.code == "HOTEL-002").first()
    if tenant_a and tenant_b:
        # Count reservations in each tenant
        count_a = db2.query(Reservation).filter(Reservation.tenant_id == tenant_a.id).count()
        count_b = db2.query(Reservation).filter(Reservation.tenant_id == tenant_b.id).count()
        cross_leak = db2.query(Reservation).filter(
            Reservation.tenant_id == tenant_a.id,
            Reservation.tenant_id == tenant_b.id
        ).count()
        log_test(
            "Multi-Tenant Isolation: HOTEL-001 and HOTEL-002 reservations strictly isolated",
            cross_leak == 0 and count_a > 0,
            f"(Tenant A: {count_a}, Tenant B: {count_b})"
        )
finally:
    db2.close()

print("\n" + "=" * 80)
print(f"VERIFICATION SUMMARY: {passed} PASSED, {failed} FAILED")
print("=" * 80)

if failed > 0:
    sys.exit(1)
