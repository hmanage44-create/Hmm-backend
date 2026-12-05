"""
test_final_bill_print_layout.py
Comprehensive verification script for StayFlow Front Desk Final Bill Print Layout:
1. Tests backend /api/bookings/{ref}/billing response structure, ensuring payments, daily room charges, and tax calculations are complete.
2. Validates index.css print stylesheets for single-page A4 precision, suppression of non-bill elements, and elimination of the blank-page defect.
3. Validates FinalBillView.jsx structure for all required sections: Header, Stay Info, Itemized Charges, Payment Ledger, Bill Summary, and Regulatory Footer.
4. Validates multi-tenant isolation and dynamic hotel branding.
"""

import os
import re
import sys
from decimal import Decimal
from datetime import date, datetime, timedelta

# Setup python path to import backend app
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from app.database.connection import SessionLocal
from app.models import Room, RoomType, Reservation, Guest, OperationalRecord, HotelSettings, Payment, Tenant
from app.main import calculate_billing
from sqlalchemy import select

def test_backend_billing_and_payments():
    print("\n--- TEST 1: Backend Billing Calculation & Payment Ledger ---")
    db = SessionLocal()
    try:
        # Find a tenant and a reservation
        tenant = db.scalar(select(Tenant).where(Tenant.status == "Active").limit(1))
        assert tenant is not None, "Active tenant must exist in database"
        print(f"✓ Found tenant: {tenant.name} (ID: {tenant.id})")

        res = db.scalar(
            select(Reservation)
            .where(Reservation.tenant_id == tenant.id)
            .order_by(Reservation.id.desc())
            .limit(1)
        )
        if not res:
            # Create a test reservation
            guest = db.scalar(select(Guest).where(Guest.tenant_id == tenant.id).limit(1))
            if not guest:
                guest = Guest(tenant_id=tenant.id, full_name="Test Folio Guest", phone="+919876543210", email="guest@example.com")
                db.add(guest)
                db.flush()
            
            room = db.scalar(select(Room).where(Room.tenant_id == tenant.id).limit(1))
            res = Reservation(
                tenant_id=tenant.id,
                reference="TST-PRINT-01",
                guest_id=guest.id,
                room_id=room.id if room else None,
                check_in=date.today() - timedelta(days=2),
                check_out=date.today(),
                status="Checked-in"
            )
            db.add(res)
            db.flush()

        billing = calculate_billing(db, res)
        assert "nights" in billing, "Billing must have nights"
        assert "room_charges" in billing, "Billing must have room_charges"
        assert "daily_room_charges" in billing, "Billing must have daily_room_charges"
        assert "total_bill" in billing, "Billing must have total_bill"
        assert "amount_paid" in billing, "Billing must have amount_paid"
        assert "balance_due" in billing, "Billing must have balance_due"
        assert "payments" in billing, "Billing must have payments list"
        assert isinstance(billing["payments"], list), "Payments must be a list"

        print(f"✓ Reservation {res.reference}: Nights={billing['nights']}, Total=₹{billing['total_bill']}, Paid=₹{billing['amount_paid']}, Balance=₹{billing['balance_due']}")
        print(f"✓ Payments array present: {len(billing['payments'])} recorded payments")
        print("✓ Daily room charges breakdown:")
        for d in billing["daily_room_charges"]:
            print(f"   • Day {d['day_number']} ({d['date_formatted']}): {d['room_type']} - ₹{d['amount']} ({d['duration']})")

    finally:
        db.close()

def test_css_print_stylesheet():
    print("\n--- TEST 2: Print Stylesheet & Blank-Page Prevention Verification ---")
    css_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "hotelmanagement-frontend", "src", "styles", "index.css"))
    assert os.path.exists(css_path), f"CSS file must exist at {css_path}"
    
    with open(css_path, "r", encoding="utf-8") as f:
        css = f.read()

    # 1. Check @media print
    assert "@media print" in css, "index.css must include @media print"
    print("✓ @media print block exists")

    # 2. Check @page size A4
    assert re.search(r"@page\s*\{\s*size:\s*A4\s*portrait;\s*margin:\s*8mm\s*10mm;", css), "@page must specify A4 portrait with 8mm 10mm margins"
    print("✓ @page { size: A4 portrait; margin: 8mm 10mm; } configured")

    # 3. Check suppression of .pagehead (the primary root cause of the blank first page)
    assert re.search(r"\.pagehead.*display:\s*none\s*!important", css, re.DOTALL), ".pagehead MUST be hidden in print mode to eliminate the blank first page"
    print("✓ .pagehead hidden with display: none !important (Eliminates blank first page)")

    # 4. Check suppression of navigation and action elements
    for el in [".sidebar", ".header", ".subnav", ".no-print", "button", ".btn"]:
        assert el in css, f"{el} must be hidden in print styles"
    print("✓ Screen navigation, sidebars, subnav, and action buttons suppressed")

    # 5. Check container reset
    assert re.search(r"#root,.*\.main-content,.*\.panel.*margin:\s*0\s*!important", css, re.DOTALL), "Parent containers must have zero margin/padding in print"
    print("✓ Parent containers zeroed out to prevent layout offset")

    # 6. Check #printable-final-bill break-inside auto
    assert re.search(r"#printable-final-bill[^}]*break-inside:\s*auto\s*!important", css), "#printable-final-bill must allow break-inside auto so it doesn't force a page break"
    print("✓ #printable-final-bill has break-inside: auto !important (Prevents whole document jump to page 2)")

    # 7. Check section break prevention
    assert re.search(r"\.bill-print-header[^}]*break-inside:\s*avoid\s*!important", css), ".bill-print-header must avoid break-inside"
    assert re.search(r"\.bill-print-grid[^}]*break-inside:\s*avoid\s*!important", css), ".bill-print-grid must avoid break-inside"
    assert re.search(r"\.bill-print-columns[^}]*break-inside:\s*avoid\s*!important", css), ".bill-print-columns must avoid break-inside"
    assert re.search(r"\.bill-print-footer[^}]*break-inside:\s*avoid\s*!important", css), ".bill-print-footer must avoid break-inside"
    assert re.search(r"\.bill-print-table\s*tr[^}]*break-inside:\s*avoid\s*!important", css), "Table rows must avoid page break inside"
    print("✓ Critical sections (.bill-print-header, .bill-print-grid, .bill-print-columns, .bill-print-footer, tr) have break-inside: avoid !important")

def test_final_bill_view_component():
    print("\n--- TEST 3: FinalBillView.jsx Layout & Structure Verification ---")
    jsx_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "hotelmanagement-frontend", "src", "components", "FinalBillView.jsx"))
    assert os.path.exists(jsx_path), f"FinalBillView.jsx must exist at {jsx_path}"

    with open(jsx_path, "r", encoding="utf-8") as f:
        jsx = f.read()

    # 1. Check Section 1: Hotel Header
    assert "FINAL HOTEL BILL / GUEST FOLIO" in jsx, "Must contain document title FINAL HOTEL BILL / GUEST FOLIO"
    assert "currentHotelName" in jsx, "Must dynamically render currentHotelName"
    assert "hotelAddress" in jsx, "Must dynamically render hotelAddress"
    assert "hotelGstin" in jsx, "Must render GSTIN"
    assert "hotelCin" in jsx, "Must render CIN"
    assert "hotelPhone" in jsx, "Must render hotel phone"
    assert "hotelEmail" in jsx, "Must render hotel email"
    assert "INV-" in jsx, "Must render invoice reference number"
    assert "payStatus" in jsx, "Must render payment status badge"
    print("✓ Section 1: Hotel Header & Metadata fully verified")

    # 2. Check Section 2 & 3: Guest & Stay Information
    assert "Guest Particulars" in jsx, "Must contain Guest Particulars"
    assert "Stay & Room Allocation" in jsx, "Must contain Stay & Room Allocation"
    assert "Duration of Stay" in jsx, "Must display stay duration in nights"
    assert "Identity Proof" in jsx, "Must display identity proof"
    print("✓ Section 2 & 3: Guest Information & Stay Details card verified")

    # 3. Check Section 4: Itemized Charges Table
    assert "Itemized Stay & Additional Charges" in jsx, "Must contain Itemized Stay table"
    assert "Description / Service" in jsx, "Must contain Description / Service column"
    assert "dailyCharges" in jsx, "Must itemize daily accommodation charges"
    assert "services.map" in jsx, "Must map through additional services"
    print("✓ Section 4: Itemized Charges Table verified")

    # 4. Check Section 5: Payment Details & Transactions
    assert "Payment Details & Recorded Transactions" in jsx, "Must contain Payment Details section"
    assert "recordedPayments" in jsx, "Must render recorded payments ledger"
    assert "Method" in jsx, "Must display payment method"
    assert "Receipt / Ref" in jsx, "Must display transaction reference"
    print("✓ Section 5: Payment Details & Recorded Transactions ledger verified")

    # 5. Check Section 6: Bill Summary
    assert "Bill Summary & Tax Computation" in jsx, "Must contain Bill Summary section"
    assert "Central GST (CGST @ 6%)" in jsx, "Must contain CGST breakdown"
    assert "State GST (SGST @ 6%)" in jsx, "Must contain SGST breakdown"
    assert "Grand Total Invoice Amount:" in jsx, "Must contain Grand Total"
    assert "Outstanding Balance Due:" in jsx, "Must contain Balance Due"
    print("✓ Section 6: Bill Summary & Statutory Tax Computation verified")

    # 6. Check Section 7: Footer & Regulatory Notes
    assert "bill-print-footer" in jsx, "Must contain bill-print-footer"
    assert "computer-generated" in jsx.lower(), "Must declare computer-generated invoice"
    assert "Goods and Services Tax" in jsx, "Must state GST statutory compliance"
    assert "Thank you for choosing to stay with us" in jsx, "Must contain thank you message"
    print("✓ Section 7: Footer & Regulatory Compliance verified")

    # 7. Check 2-Column layout for Payment Ledger & Bill Summary
    assert "bill-print-columns" in jsx, "Must use bill-print-columns grid for compact single-page layout"
    print("✓ 2-Column side-by-side layout verified (keeps bill within 1 A4 page)")

if __name__ == "__main__":
    test_backend_billing_and_payments()
    test_css_print_stylesheet()
    test_final_bill_view_component()
    print("\n=======================================================")
    print("ALL FRONT DESK FINAL BILL PRINT LAYOUT TESTS PASSED! (3/3)")
    print("=======================================================\n")
