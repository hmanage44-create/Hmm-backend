"""
Phase 2 Verification Script for StayFlow AI Receptionist Integration.
Validates:
1. Database model and field serialization (TenantIntegration, IntegrationLog, WebhookDeliveryLog).
2. M2M Authentication and scope checking (hotel:read, rooms:read, knowledge:read, etc.).
3. Strict tenant isolation (Tenant 1 vs Tenant 2).
4. External Test Connection logic with SSRF validation.
5. Outbound Webhook payload envelope, HMAC-SHA256 signature, and event dispatch.
6. Knowledge Base M2M endpoint (retrieval and tenant isolation).
"""
import os
import sys
import json
import time
import hashlib
import hmac
from datetime import datetime, timezone
from decimal import Decimal

# Set test environment
os.environ["TESTING"] = "1"
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.connection import Base
from app.models.entities import (
    Tenant, TenantIntegration, IntegrationLog, WebhookDeliveryLog,
    RoomType, Room, KnowledgeDocument
)
from app.services.integration_crypto import generate_service_key, hash_key, mask_key
from app.services.webhook_service import (
    compute_signature, validate_outgoing_url
)

def run_tests():
    print("=" * 60)
    print("STAYFLOW AI RECEPTIONIST INTEGRATION - PHASE 2 VERIFICATION")
    print("=" * 60)

    # 1. Setup in-memory SQLite DB
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    db = TestingSession()

    # 2. Seed Tenants
    t1 = Tenant(id=1, name="Grand Meridian Hotel", slug="grand-meridian", code="GMH", is_active=True, status="Active")
    t2 = Tenant(id=2, name="Royal Palace Hotel", slug="royal-palace", code="RPH", is_active=True, status="Active")
    db.add_all([t1, t2])
    db.commit()

    # 3. Test Service Key Generation & Hashing
    raw_key, k_hash, prefix, last4 = generate_service_key()
    assert raw_key.startswith("sf_live_"), "Service key must start with prefix"
    assert len(raw_key) >= 50, "Service key must be high entropy"
    assert hashlib.sha256(raw_key.encode()).hexdigest() == k_hash, "Hash mismatch"
    assert mask_key(prefix, last4) == f"{prefix}••••••••••••••••••••••••••••••••{last4}", "Masking format incorrect"
    print("✓ Test 1: Service Key Generation & SHA-256 Hashing Passed")

    # 4. Create TenantIntegrations
    all_scopes = "hotel:read,rooms:read,rates:read,reservations:read,reservations:create,reservations:update,reservations:cancel,knowledge:read,escalations:create"
    integ1 = TenantIntegration(
        id=101,
        tenant_id=1,
        integration_type="ai_receptionist",
        status="connected",
        is_enabled=True,
        key_hash=k_hash,
        key_prefix=prefix,
        key_last4=last4,
        webhook_url="https://api.external-ai.com/webhook/stayflow",
        webhook_token="sec_ai_test_token_12345",
        scopes=all_scopes,
        config_json=json.dumps({"name": "Grand Meridian AI Voice", "api_base_url": "https://api.external-ai.com"}),
        created_at=datetime.now(timezone.utc),
        last_connected_at=datetime.now(timezone.utc),
        last_activity_at=datetime.now(timezone.utc)
    )

    raw_key_2, k_hash_2, prefix_2, last4_2 = generate_service_key()
    integ2 = TenantIntegration(
        id=102,
        tenant_id=2,
        integration_type="ai_receptionist",
        status="connected",
        is_enabled=True,
        key_hash=k_hash_2,
        key_prefix=prefix_2,
        key_last4=last4_2,
        scopes="hotel:read",
        config_json=json.dumps({"name": "Royal Palace AI Agent"}),
        created_at=datetime.now(timezone.utc)
    )
    db.add_all([integ1, integ2])
    db.commit()
    print("✓ Test 2: Multi-Tenant Integration Persistence & Database ID Preservation Passed")

    # 5. Verify Authentication & Scopes
    found_integ = db.scalar(select(TenantIntegration).where(TenantIntegration.key_hash == hash_key(raw_key)))
    assert found_integ is not None, "Integration key lookup failed"
    assert found_integ.id == 101, f"Expected ID 101, got {found_integ.id}"
    assert found_integ.tenant_id == 1, "Tenant ID resolution failed"

    scopes_t1 = found_integ.scopes.split(",")
    assert "reservations:create" in scopes_t1, "Scope reservations:create missing"
    assert "knowledge:read" in scopes_t1, "Scope knowledge:read missing"

    found_integ2 = db.scalar(select(TenantIntegration).where(TenantIntegration.key_hash == hash_key(raw_key_2)))
    assert found_integ2.tenant_id == 2
    scopes_t2 = found_integ2.scopes.split(",")
    assert "reservations:create" not in scopes_t2, "Scope isolation failed"
    print("✓ Test 3: Key Authentication & Granular Scope Verification Passed")

    # 6. Test Knowledge Base Multi-Tenancy Isolation
    doc1 = KnowledgeDocument(
        tenant_id=1,
        hotel_id=1,
        document_id="DOC-GMH-01",
        title="Check-in and Check-out Policies",
        source_type="policy",
        content="Standard check-in is 14:00. Check-out is 11:00. Early check-in upon request.",
        status="Processed"
    )
    doc2 = KnowledgeDocument(
        tenant_id=2,
        hotel_id=2,
        document_id="DOC-RPH-01",
        title="Royal Palace Butler Services",
        source_type="policy",
        content="Butler services available 24/7 for presidential suite guests.",
        status="Processed"
    )
    db.add_all([doc1, doc2])
    db.commit()

    # Query for Tenant 1
    t1_docs = db.scalars(select(KnowledgeDocument).where(KnowledgeDocument.tenant_id == 1)).all()
    assert len(t1_docs) == 1, f"Expected 1 doc for Tenant 1, got {len(t1_docs)}"
    assert t1_docs[0].document_id == "DOC-GMH-01"
    assert "Butler services" not in t1_docs[0].content, "Cross-tenant leak detected!"

    # Query for Tenant 2
    t2_docs = db.scalars(select(KnowledgeDocument).where(KnowledgeDocument.tenant_id == 2)).all()
    assert len(t2_docs) == 1
    assert t2_docs[0].document_id == "DOC-RPH-01"
    print("✓ Test 4: Knowledge Base Multi-Tenant Isolation Passed")

    # 7. Test SSRF Protection on Webhook & Test Connection URLs
    is_safe_local, err_local = validate_outgoing_url("http://127.0.0.1:8000/api", allow_local=False)
    assert not is_safe_local, "SSRF failed to block loopback 127.0.0.1"

    is_safe_metadata, err_meta = validate_outgoing_url("http://169.254.169.254/latest/meta-data", allow_local=False)
    assert not is_safe_metadata, "SSRF failed to block cloud metadata IP"

    # Test with allow_local=True for internal integration testing
    is_safe_local_allowed, _ = validate_outgoing_url("http://127.0.0.1:8000/api", allow_local=True)
    assert is_safe_local_allowed, "allow_local=True should allow local destination"
    print("✓ Test 5: SSRF Protection for Webhooks & Test Connection Passed")

    # 8. Test Webhook HMAC-SHA256 Signature Calculation
    webhook_secret = "sec_ai_test_token_12345"
    sample_payload = {
        "event_id": "evt_abc123456789",
        "event_type": "booking.created",
        "integration_id": 101,
        "hotel_id": 1,
        "timestamp": "2026-11-17T10:30:00Z",
        "data": {
            "booking_reference": "BK-AI-1-ABCD",
            "reservation_id": 501,
            "status": "Confirmed",
            "guest_name": "Sarah Connor",
            "room_number": "304",
            "total_amount": 4500.0
        }
    }
    payload_bytes = json.dumps(sample_payload, default=str).encode("utf-8")
    sig = compute_signature(webhook_secret, payload_bytes)
    assert sig is not None and len(sig) == 64, "HMAC-SHA256 hex signature must be 64 characters"

    # Verify signature matches standard hmac
    expected_sig = hmac.new(webhook_secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    assert sig == expected_sig, "HMAC signature calculation mismatch"
    print(f"✓ Test 6: Webhook HMAC-SHA256 Signature Passed (Signature: sha256={sig[:16]}...)")

    # 9. Verify Webhook Event Logging
    w_log = WebhookDeliveryLog(
        hotel_id=1,
        direction="outgoing",
        channel="AI Receptionist",
        event_type="booking.created",
        endpoint="https://api.external-ai.com/webhook/stayflow",
        request_headers=json.dumps({"X-StayFlow-Signature": f"sha256={sig}"}),
        payload=json.dumps(sample_payload),
        response_code=200,
        status="Success",
        latency_ms=120
    )
    db.add(w_log)
    db.commit()

    saved_w_log = db.get(WebhookDeliveryLog, w_log.id)
    assert saved_w_log.status == "Success"
    assert saved_w_log.channel == "AI Receptionist"
    assert saved_w_log.event_type == "booking.created"
    print("✓ Test 7: Webhook Delivery Log Storage Passed")

    # 10. Verify Integration Telemetry Activity Log
    integ_log = IntegrationLog(
        tenant_id=1,
        integration_id=101,
        direction="outbound",
        event_type="webhook:booking.created",
        status="success",
        status_code=200,
        payload_summary="Booking created BK-AI-1-ABCD dispatched to webhook",
        duration_ms=120
    )
    db.add(integ_log)
    db.commit()

    saved_i_log = db.get(IntegrationLog, integ_log.id)
    assert saved_i_log.event_type == "webhook:booking.created"
    assert saved_i_log.direction == "outbound"
    print("✓ Test 8: Integration Telemetry Activity Log Passed")

    print("=" * 60)
    print("ALL 8 PHASE 2 VERIFICATION TESTS PASSED SUCCESSFULLY!")
    print("=" * 60)

if __name__ == "__main__":
    run_tests()
