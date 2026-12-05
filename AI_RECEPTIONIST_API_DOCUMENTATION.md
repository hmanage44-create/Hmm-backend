# StayFlow AI Receptionist Machine-to-Machine (M2M) API Specification
**Version:** 2.4.0  
**Target:** External AI Receptionist Voice & Chat Engine Integration  
**Protocol:** REST over HTTPS  
**Authentication:** SHA-256 Service Key Header (`X-Integration-Key` or `Authorization: Bearer <key>`)

---

## 1. Overview & Architecture

StayFlow provides a dedicated, high-throughput Machine-to-Machine (M2M) integration layer designed for autonomous voice bots and conversational AI agents.

### Core Security & Isolation Principles:
1. **Tenant Isolation by Cryptographic Key**: The external AI service never sends `tenant_id` or `hotel_id` in request payloads. The hotel tenant is resolved automatically and securely by matching the SHA-256 hash of the provided service key against `tenant_integrations`.
2. **Zero Plaintext Key Storage**: StayFlow never stores the plaintext secret key. It stores only `hashlib.sha256(key).hexdigest()`.
3. **Granular RBAC Scope Enforcement**: Each integration key is granted a comma-separated list of scopes. Calls lacking the required scope are rejected with `HTTP 403 Forbidden`.
4. **Caller Privacy & Anti-PII Leakage**: Unverified phone callers can only retrieve sanitized booking records with masked guest names and phone numbers. Full PII requires passing an SMS/Voice OTP verification challenge.
5. **Concurrency-Safe Idempotent Bookings**: Room allocations employ SQL row-level concurrency locking (`SELECT ... FOR UPDATE`), preventing double bookings even under concurrent call spikes.

---

## 2. Authentication & Headers

Every request from the external AI Receptionist must include the generated service key in one of the following HTTP headers:

### Primary Header (Recommended)
```http
X-Integration-Key: sf_live_8F3aBc9dE2F...
```

### Alternative Headers
```http
X-Service-Key: sf_live_8F3aBc9dE2F...
Authorization: Bearer sf_live_8F3aBc9dE2F...
```

### Identification Headers
For tracking across microservices, StayFlow attaches or recognizes:
- `X-Integration-Id`: The integer ID of the `TenantIntegration` record in StayFlow.
- `X-Hotel-Id`: The integer ID of the hotel tenant.

### Scopes Reference

| Scope | Capability Granted |
| :--- | :--- |
| `hotel:read` | Read hotel profile, contact details, policies, amenities, and check-in/out hours. |
| `knowledge:read` | Query hotel FAQs and retrieve processed hotel knowledge base documents. |
| `rooms:read` | List room types, bed types, and query date-range room availability. |
| `rates:read` | Compute real-time room pricing, weekend rates, extra guest fees, and taxes. |
| `reservations:read` | Search and inspect existing reservations. (PII is masked for unverified callers). |
| `reservations:create` | Book rooms and create confirmed reservations. Requires `Idempotency-Key` header. |
| `reservations:update` | Modify check-in/out dates, guest counts, room types, or special requests. |
| `reservations:cancel` | Cancel reservations and release room inventory. |
| `escalations:create` | Create guest service tickets and dispatch requests to hotel front desk staff. |
| `*` | Full administrative super-scope granting access to all endpoints. |

---

## 3. Endpoints Reference

### 3.1 Health & Connectivity Check
Verifies that the integration credentials are valid, the hotel tenant is active, and returns enabled capabilities.

- **Method:** `GET`
- **URL:** `/api/integrations/health` (or `/api/integrations/connection/health`)
- **Headers:** `X-Integration-Key: <key>`
- **Scope Required:** None (Base M2M Auth)

#### Success Response (`HTTP 200 OK`)
```json
{
  "status": "ok",
  "authenticated": true,
  "service": "StayFlow External Integrations API",
  "timestamp": "2026-11-17T10:30:00Z",
  "hotel": {
    "id": 1,
    "code": "GMH",
    "name": "Grand Meridian Hotel",
    "status": "Active"
  },
  "integration": {
    "id": 101,
    "name": "Grand Meridian AI Receptionist",
    "status": "connected",
    "is_enabled": true,
    "scopes": [
      "hotel:read",
      "rooms:read",
      "rates:read",
      "reservations:read",
      "reservations:create",
      "reservations:update",
      "reservations:cancel",
      "knowledge:read",
      "escalations:create"
    ]
  }
}
```

---

### 3.2 Hotel Details & Policies
Fetches property information, address, check-in/check-out policies, cancellation rules, amenities, and tax rates.

- **Method:** `GET`
- **URL:** `/api/integrations/hotel/details`
- **Headers:** `X-Integration-Key: <key>`
- **Scope Required:** `hotel:read`

#### Success Response (`HTTP 200 OK`)
```json
{
  "hotel_id": 1,
  "code": "GMH",
  "name": "Grand Meridian Hotel",
  "address": "100 Marina Boulevard, Chennai, Tamil Nadu, 600001",
  "phone": "+91 44 2840 0000",
  "email": "frontdesk@grandmeridian.com",
  "check_in_time": "14:00",
  "check_out_time": "11:00",
  "cancellation_policy": {
    "notice_hours": 24,
    "fee_policy": "One Night Fee"
  },
  "tax_rate_percent": 12.0,
  "currency": "INR",
  "amenities": [
    "High-speed Wi-Fi",
    "Outdoor Infinity Pool",
    "24/7 Gymnasium",
    "Airport Shuttle"
  ]
}
```

---

### 3.3 Hotel Knowledge Base & FAQs
Allows the external AI Receptionist to sync hotel knowledge documents, FAQs, and policies.

- **Method:** `GET`
- **URL:** `/api/integrations/ai-receptionist/knowledge` (or `/api/integrations/knowledge`)
- **Headers:** `X-Integration-Key: <key>`
- **Scope Required:** `knowledge:read`
- **Query Parameters:**
  - `source_type` (optional): Filter by category (e.g. `policy`, `faq`, `menu`, `SOP`, `text`).
  - `search` (optional): Keyword search across titles and document content.
  - `limit` (optional, default 50, max 200).
  - `offset` (optional, default 0).

#### Success Response (`HTTP 200 OK`)
```json
{
  "status": "ok",
  "hotel_id": 1,
  "hotel_name": "Grand Meridian Hotel",
  "total": 12,
  "limit": 50,
  "offset": 0,
  "documents": [
    {
      "document_id": "DOC-GMH-01",
      "title": "Check-in, Check-out & Baggage Storage Policy",
      "source_type": "policy",
      "chunk_count": 3,
      "content_summary": "Standard check-in begins at 14:00. Early check-in is subject to availability...",
      "content": "Full text of the policy document...",
      "updated_at": "2026-11-17T09:15:00Z"
    }
  ]
}
```

---

### 3.4 Conversational Knowledge Chat Inquiry
Direct natural-language inquiry endpoint for real-time guest questions during live phone calls.

- **Method:** `POST`
- **URL:** `/api/integrations/ai-receptionist/chat`
- **Headers:** `X-Integration-Key: <key>`
- **Scope Required:** `knowledge:read`

#### Request Body
```json
{
  "query": "Is breakfast complimentary and what time is it served?",
  "guest_phone": "+919876543210",
  "session_id": "call_sess_abc123"
}
```

#### Success Response (`HTTP 200 OK`)
```json
{
  "answer": "Breakfast is complimentary for all Deluxe and Suite bookings, served from 07:00 to 10:30 at The Glasshouse Restaurant.",
  "hotel_info": {
    "name": "Grand Meridian Hotel",
    "check_in_time": "14:00",
    "check_out_time": "11:00"
  },
  "session_id": "call_sess_abc123"
}
```

---

### 3.5 Room Types & Inventory
Lists all active room categories, bed arrangements, max guest capacities, and total counts.

- **Method:** `GET`
- **URL:** `/api/integrations/ai-receptionist/rooms`
- **Headers:** `X-Integration-Key: <key>`
- **Scope Required:** `rooms:read`

#### Success Response (`HTTP 200 OK`)
```json
{
  "tenant_id": 1,
  "hotel_name": "Grand Meridian Hotel",
  "room_types": [
    {
      "id": 1,
      "name": "Deluxe King",
      "description": "Spacious 350 sq ft room with King Bed and city view.",
      "max_occupancy": 3,
      "bed_type": "King-size Bed",
      "base_price": 4000.0,
      "total_inventory": 20
    }
  ]
}
```

---

### 3.6 Date-Range Room Availability Check
Checks operational room availability for specified check-in and check-out dates.

- **Method:** `GET`
- **URL:** `/api/integrations/rooms/availability` (or `/api/integrations/ai-receptionist/availability`)
- **Headers:** `X-Integration-Key: <key>`
- **Scope Required:** `rooms:read`
- **Query Parameters:**
  - `check_in` (required, YYYY-MM-DD): Arrival date.
  - `check_out` (required, YYYY-MM-DD): Departure date.
  - `adults` (optional, default 1): Number of adults.
  - `children` (optional, default 0): Number of children.
  - `room_type_id` (optional, integer): Specific room category filter.

#### Success Response (`HTTP 200 OK`)
```json
{
  "check_in": "2026-11-20",
  "check_out": "2026-11-23",
  "nights": 3,
  "available_room_types": [
    {
      "room_type_id": 1,
      "name": "Deluxe King",
      "available_count": 6,
      "base_price_per_night": 4000.0,
      "max_occupancy": 3,
      "bed_type": "King-size Bed"
    }
  ]
}
```

---

### 3.7 Dynamic Rates & Pricing Calculation
Calculates exact itemized tariffs including weekend surcharges, extra guest charges, and taxes.

- **Method:** `GET`
- **URL:** `/api/integrations/rooms/rates` (or `/api/integrations/ai-receptionist/rooms/rates`)
- **Headers:** `X-Integration-Key: <key>`
- **Scope Required:** `rates:read`
- **Query Parameters:** `check_in`, `check_out`, `adults`, `children`, `room_type_id` (or `room_type`).

#### Success Response (`HTTP 200 OK`)
```json
{
  "room_type_id": 1,
  "room_type_name": "Deluxe King",
  "nights": 3,
  "base_rate_per_night": 4000.0,
  "subtotal": 12000.0,
  "extra_guest_charges": 800.0,
  "taxes": 1536.0,
  "total_amount": 14336.0,
  "currency": "INR"
}
```

---

### 3.8 Reservation Creation (2-Phase Idempotent & Concurrency Safe)
Allocates an operational room and creates a confirmed booking.

- **Method:** `POST`
- **URL:** `/api/integrations/reservations` (or `/api/integrations/ai-receptionist/bookings`)
- **Headers:**
  - `X-Integration-Key: <key>`
  - `Idempotency-Key: <unique-uuid>` *(Mandatory for retry safety)*
- **Scope Required:** `reservations:create`

#### Request Body
```json
{
  "guest_name": "Sarah Connor",
  "guest_phone": "+919876543210",
  "guest_email": "sarah.connor@example.com",
  "check_in_date": "2026-11-20",
  "check_out_date": "2026-11-23",
  "room_type_id": 1,
  "adults": 2,
  "children": 0,
  "special_requests": "Late arrival at 20:00, quiet room",
  "payment_method": "Pay At Hotel"
}
```

#### Success Response (`HTTP 201 Created`)
```json
{
  "success": true,
  "booking_reference": "BK-AI-1-98421A",
  "reservation_id": 1042,
  "status": "Confirmed",
  "room_number": "304",
  "room_type": "Deluxe King",
  "check_in_date": "2026-11-20",
  "check_out_date": "2026-11-23",
  "nights": 3,
  "total_amount": 14336.0,
  "currency": "INR",
  "guest_name": "Sarah Connor",
  "guest_phone": "+919876543210"
}
```

#### Error Response – No Rooms Available (`HTTP 409 Conflict`)
```json
{
  "detail": "No operational room is available for the selected room type and dates."
}
```

---

### 3.9 Booking Lookup with Caller Verification (Zero PII Leakage)
Protects guest privacy during inbound phone inquiries.

- **Method:** `GET`
- **URL:** `/api/integrations/ai-receptionist/bookings/{booking_ref}`
- **Headers:**
  - `X-Integration-Key: <key>`
  - `X-Verification-Token: <token>` *(Optional)*
- **Scope Required:** `reservations:read`

#### Case A: Unverified Caller (Without Token)
Returns masked guest identity to prevent caller enumeration:
```json
{
  "booking_reference": "BK-AI-1-98421A",
  "status": "Confirmed",
  "check_in_date": "2026-11-20",
  "check_out_date": "2026-11-23",
  "room_type": "Deluxe King",
  "guest_name_masked": "S***h C****r",
  "phone_last4": "3210",
  "is_verified": false,
  "verification_required": true
}
```

#### Case B: Verified Caller (With Valid Token)
Returns complete reservation details:
```json
{
  "booking_reference": "BK-AI-1-98421A",
  "reservation_id": 1042,
  "status": "Confirmed",
  "guest": {
    "full_name": "Sarah Connor",
    "phone": "+919876543210",
    "email": "sarah.connor@example.com"
  },
  "room_number": "304",
  "check_in": "2026-11-20",
  "check_out": "2026-11-23",
  "total_amount": 14336.0,
  "special_requests": "Late arrival at 20:00, quiet room",
  "is_verified": true
}
```

---

### 3.10 Caller Verification & OTP Exchange

#### Step 1: Request Verification Challenge
Dispatches a 6-digit OTP to the registered guest phone.
- **Method:** `POST`
- **URL:** `/api/integrations/ai-receptionist/bookings/{booking_ref}/request-verification`
- **Scope:** `reservations:read`

```json
{
  "success": true,
  "message": "Verification challenge dispatched to guest phone on file.",
  "challenge_method": "sms_otp"
}
```

#### Step 2: Validate OTP Code
Exchanges the OTP for an ephemeral verification token valid for 15 minutes.
- **Method:** `POST`
- **URL:** `/api/integrations/ai-receptionist/bookings/{booking_ref}/verify-otp`
- **Body:** `{ "otp_code": "123456" }`

```json
{
  "success": true,
  "verification_token": "ver_tok_8f921bc490...",
  "expires_in_seconds": 900
}
```

---

### 3.11 Reservation Modification
Updates dates, occupants, or special requests.

- **Method:** `PUT` (or `PATCH`)
- **URL:** `/api/integrations/reservations/{reservation_id}`
- **Headers:** `X-Integration-Key: <key>`
- **Scope Required:** `reservations:update`

#### Request Body
```json
{
  "check_in_date": "2026-11-21",
  "check_out_date": "2026-11-24",
  "adults": 2,
  "special_requests": "Quiet room, extra pillows"
}
```

#### Success Response (`HTTP 200 OK`)
```json
{
  "id": 1042,
  "booking_reference": "BK-AI-1-98421A",
  "status": "Confirmed",
  "dates": {
    "check_in": "2026-11-21",
    "check_out": "2026-11-24",
    "nights": 3
  },
  "pricing": {
    "total_price": 14336.0,
    "currency": "INR"
  },
  "message": "Reservation updated successfully."
}
```

---

### 3.12 Reservation Cancellation
Cancels an active booking, releases inventory, and applies cancellation policies.

- **Method:** `POST` (or `DELETE`)
- **URL:** `/api/integrations/reservations/{reservation_id}/cancel`
- **Headers:** `X-Integration-Key: <key>`
- **Scope Required:** `reservations:cancel`

#### Request Body
```json
{
  "reason": "Guest schedule changed",
  "cancellation_fee": 0.0
}
```

#### Success Response (`HTTP 200 OK`)
```json
{
  "id": 1042,
  "booking_reference": "BK-AI-1-98421A",
  "status": "Cancelled",
  "cancellation_reason": "Guest schedule changed",
  "cancelled_at": "2026-11-17T11:00:00Z",
  "message": "Reservation cancelled successfully."
}
```

---

### 3.13 Human Staff Escalation / Service Requests
Creates a high-priority task in the Front Desk dispatch queue when an AI caller requests human assistance.

- **Method:** `POST`
- **URL:** `/api/integrations/ai-receptionist/service-requests`
- **Headers:** `X-Integration-Key: <key>`
- **Scope Required:** `escalations:create`

#### Request Body
```json
{
  "guest_name": "Sarah Connor",
  "caller_phone": "+919876543210",
  "room_number": "304",
  "category": "front_desk",
  "priority": "high",
  "description": "Guest requests manager callback regarding airport luggage assistance."
}
```

#### Success Response (`HTTP 201 Created`)
```json
{
  "id": 842,
  "status": "PENDING",
  "title": "AI Request: Front Desk - Room 304",
  "message": "Service request dispatched to hotel staff successfully."
}
```

---

### 3.14 Telemetry & Activity Log Ingestion
Allows the AI Receptionist to record voice call transcripts and durations into StayFlow's audit log.

- **Method:** `POST`
- **URL:** `/api/integrations/ai-receptionist/log-activity`
- **Headers:** `X-Integration-Key: <key>`

#### Request Body
```json
{
  "event_type": "call_completed",
  "duration_ms": 45000,
  "payload_summary": "Inbound inquiry about check-out timing",
  "call_transcript": "Guest: What time is check-out? Agent: Check-out is at 11:00 AM."
}
```

---

## 4. Outbound Webhooks Contract

StayFlow dispatches outbound HTTP POST webhooks to the configured `webhook_url` when key lifecycle events occur.

### 4.1 Supported Events
1. **`booking.created`**: Fired when a new reservation is booked.
2. **`booking.modified`**: Fired when dates, guests, or room allocation changes.
3. **`booking.cancelled`**: Fired when a reservation is cancelled.
4. **`service_request.created`**: Fired when an escalation service request is logged.
5. **`service_request.updated`**: Fired when hotel staff resolves or updates a service ticket.

### 4.2 Webhook Headers
StayFlow includes cryptographic headers on every outbound dispatch:
```http
POST /webhook/stayflow HTTP/1.1
Host: api.external-ai.com
Content-Type: application/json
User-Agent: StayFlow-AI-Webhook-Dispatcher/2.0
X-StayFlow-Event: booking.created
X-StayFlow-Event-Id: evt_9a8b7c6d5e4f
X-StayFlow-Delivery: del_123456
X-StayFlow-Timestamp: 1763375400
X-StayFlow-Signature: sha256=7932fe27814b2a1d...
X-Integration-Id: 101
X-Hotel-Id: 1
```

### 4.3 Webhook Payload Format
```json
{
  "event_id": "evt_9a8b7c6d5e4f",
  "event_type": "booking.created",
  "integration_id": 101,
  "hotel_id": 1,
  "timestamp": "2026-11-17T10:30:00Z",
  "data": {
    "booking_reference": "BK-AI-1-98421A",
    "reservation_id": 1042,
    "status": "Confirmed",
    "guest_name": "Sarah Connor",
    "room_number": "304",
    "check_in": "2026-11-20",
    "check_out": "2026-11-23",
    "total_amount": 14336.0
  }
}
```

### 4.4 Webhook HMAC-SHA256 Signature Verification

#### Python Example
```python
import hmac
import hashlib

def verify_stayflow_signature(payload_bytes: bytes, signature_header: str, secret: str) -> bool:
    if not signature_header.startswith("sha256="):
        return False
    received_sig = signature_header[7:]
    expected_sig = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(received_sig, expected_sig)
```

#### Node.js / Express Example
```javascript
const crypto = require('crypto');

function verifyStayFlowSignature(rawBody, signatureHeader, secret) {
  if (!signatureHeader || !signatureHeader.startsWith('sha256=')) {
    return false;
  }
  const receivedSig = signatureHeader.slice(7);
  const expectedSig = crypto
    .createHmac('sha256', secret)
    .update(rawBody)
    .digest('hex');
  return crypto.timingSafeEqual(Buffer.from(receivedSig), Buffer.from(expectedSig));
}
```

---

## 5. Error Responses Reference

StayFlow adheres to standard HTTP error codes:

| Code | Meaning | Common Cause |
| :--- | :--- | :--- |
| `400 Bad Request` | Invalid payload or format | Invalid date range (check_out <= check_in) or missing field. |
| `401 Unauthorized` | Authentication failure | Missing `X-Integration-Key` header or invalid key hash. |
| `403 Forbidden` | Authorization / Scope failure | The service key lacks the required scope (e.g. `reservations:create`). |
| `404 Not Found` | Resource not found | Booking reference or room type does not exist for this hotel. |
| `409 Conflict` | Concurrency / Inventory conflict | Room already booked for dates or concurrent double-booking conflict. |
| `429 Too Many Requests` | Rate limit exceeded | Exceeded rate limit (120 requests/minute per hotel integration). |
| `500 Server Error` | Internal exception | Unexpected database or internal failure. |

