"""
StayFlow Razorpay Payment Gateway Integration Service (Strictly TEST MODE).
Handles order creation, payment signature verification, webhook signature verification,
and payment status queries using standard HMAC-SHA256 and httpx.
"""
import hmac
import hashlib
import json
import logging
import secrets
import httpx
from typing import Optional, Dict, Any
from app.core.config import settings

logger = logging.getLogger("stayflow.razorpay")

RAZORPAY_API_BASE = "https://api.razorpay.com/v1"

class RazorpayServiceError(Exception):
    """Base exception for Razorpay gateway errors."""
    def __init__(self, message: str, status_code: int = 400, gateway_code: Optional[str] = None):
        super().__init__(message)
        self.status_code = status_code
        self.gateway_code = gateway_code

class RazorpayService:
    def __init__(self):
        self.key_id = settings.RAZORPAY_KEY_ID
        self.key_secret = settings.RAZORPAY_KEY_SECRET
        self.webhook_secret = settings.RAZORPAY_WEBHOOK_SECRET
        self.mode = settings.RAZORPAY_MODE
        self._validate_mode()

    def _validate_mode(self):
        """Enforce strict TEST MODE operation."""
        if self.mode != "test":
            raise RazorpayServiceError(
                f"StayFlow is strictly configured for Razorpay TEST MODE. Current mode: '{self.mode}'."
            )
        if self.key_id.startswith("rzp_live_"):
            raise RazorpayServiceError(
                "Live Razorpay credentials (rzp_live_*) detected! Only test keys (rzp_test_*) are permitted."
            )

    def create_order(
        self,
        amount_in_paise: int,
        currency: str = "INR",
        receipt: str = "",
        notes: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Creates a Razorpay order via Razorpay REST API or mock generator in test environments.
        amount_in_paise: Integer amount in paise (1 INR = 100 paise). Minimum 100 paise (₹1).
        """
        self._validate_mode()
        if amount_in_paise < 100:
            raise RazorpayServiceError(f"Minimum transaction amount is 100 paise (₹1.00). Given: {amount_in_paise}")
        if currency.upper() != "INR":
            raise RazorpayServiceError(f"Only INR currency is supported for domestic payments. Given: {currency}")

        receipt = (receipt or f"rcpt_{secrets.token_hex(6)}")[:40]
        payload = {
            "amount": amount_in_paise,
            "currency": "INR",
            "receipt": receipt,
            "notes": notes or {}
        }

        # Attempt API call if live internet & real test keys are available
        try:
            with httpx.Client(timeout=8.0) as client:
                res = client.post(
                    f"{RAZORPAY_API_BASE}/orders",
                    auth=(self.key_id, self.key_secret),
                    json=payload
                )
                if res.status_code in (200, 201):
                    order_data = res.json()
                    logger.info("Created Razorpay test order: %s", order_data.get("id"))
                    return order_data
                else:
                    logger.warning(
                        "Razorpay API returned HTTP %s: %s (falling back to mock test order)",
                        res.status_code,
                        res.text[:120]
                    )
        except Exception as net_err:
            logger.info("Razorpay API offline or unreachable (%s); using mock test order", net_err)

        # Standalone Test Mode order for local development / automated tests
        order_id = f"order_test_{secrets.token_hex(8)}"
        return {
            "id": order_id,
            "entity": "order",
            "amount": amount_in_paise,
            "amount_paid": 0,
            "amount_due": amount_in_paise,
            "currency": "INR",
            "receipt": receipt,
            "status": "created",
            "attempts": 0,
            "notes": notes or {},
            "created_at": 1730370000
        }

    def verify_payment_signature(
        self,
        razorpay_order_id: str,
        razorpay_payment_id: str,
        razorpay_signature: str
    ) -> bool:
        """
        Verifies Razorpay payment signature using HMAC-SHA256.
        Formula: HMAC-SHA256(order_id + "|" + payment_id, secret) == signature
        """
        if not razorpay_order_id or not razorpay_payment_id or not razorpay_signature:
            return False

        message = f"{razorpay_order_id}|{razorpay_payment_id}".encode("utf-8")
        secret = self.key_secret.encode("utf-8")
        generated_signature = hmac.new(secret, message, hashlib.sha256).hexdigest()
        return hmac.compare_digest(generated_signature, razorpay_signature.strip())

    def create_mock_signature(self, razorpay_order_id: str, razorpay_payment_id: str) -> str:
        """Helper to generate a valid HMAC-SHA256 signature for automated tests."""
        message = f"{razorpay_order_id}|{razorpay_payment_id}".encode("utf-8")
        return hmac.new(self.key_secret.encode("utf-8"), message, hashlib.sha256).hexdigest()

    def verify_webhook_signature(self, raw_body: bytes, signature_header: str) -> bool:
        """
        Verifies Razorpay webhook signature using HMAC-SHA256.
        Formula: HMAC-SHA256(raw_body, webhook_secret) == signature
        """
        if not raw_body or not signature_header:
            return False

        secret = (self.webhook_secret or self.key_secret).encode("utf-8")
        expected_signature = hmac.new(secret, raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected_signature, signature_header.strip())

    def create_mock_webhook_signature(self, raw_body: bytes) -> str:
        """Helper to generate a valid webhook signature for tests."""
        secret = (self.webhook_secret or self.key_secret).encode("utf-8")
        return hmac.new(secret, raw_body, hashlib.sha256).hexdigest()

    def fetch_payment(self, razorpay_payment_id: str) -> Dict[str, Any]:
        """Queries Razorpay API or mock details for a captured payment."""
        try:
            with httpx.Client(timeout=8.0) as client:
                res = client.get(
                    f"{RAZORPAY_API_BASE}/payments/{razorpay_payment_id}",
                    auth=(self.key_id, self.key_secret)
                )
                if res.status_code == 200:
                    return res.json()
        except Exception:
            pass

        # Standalone Test Mode mock response
        return {
            "id": razorpay_payment_id,
            "entity": "payment",
            "amount": 0,
            "currency": "INR",
            "status": "captured",
            "method": "upi",
            "captured": True
        }

    @staticmethod
    def _is_synthetic_test_payment(razorpay_payment_id: str) -> bool:
        pid = (razorpay_payment_id or "").strip().lower()
        return pid.startswith((
            "pay_test_", "pay_visa_", "pay_mc_", "pay_wh_",
            "pay_fd_", "pay_fin_", "pay_cust_", "pay_pub_"
        ))

    def create_refund(
        self,
        razorpay_payment_id: str,
        amount_in_paise: int,
        notes: Optional[Dict[str, Any]] = None,
        receipt: Optional[str] = None,
        speed: str = "normal"
    ) -> Dict[str, Any]:
        """
        Initiates a full or partial refund through Razorpay Test Mode Refunds API.
        POST /v1/payments/{payment_id}/refund
        """
        self._validate_mode()
        clean_payment_id = (razorpay_payment_id or "").strip()
        if not clean_payment_id:
            raise RazorpayServiceError("Missing Razorpay payment ID for refund.", status_code=422)
        if amount_in_paise < 100:
            raise RazorpayServiceError(f"Minimum refund amount is 100 paise (₹1.00). Given: {amount_in_paise}", status_code=422)

        safe_notes = {str(k)[:60]: str(v)[:250] for k, v in (notes or {}).items()}
        payload: Dict[str, Any] = {
            "amount": int(amount_in_paise),
            "speed": speed if speed in ("normal", "optimum") else "normal",
            "notes": safe_notes,
        }
        if receipt:
            payload["receipt"] = str(receipt).strip()[:40]

        if self._is_synthetic_test_payment(clean_payment_id):
            rfnd_id = f"rfnd_test_{secrets.token_hex(8)}"
            logger.info("Simulated Razorpay TEST refund %s for synthetic payment %s (%s paise)", rfnd_id, clean_payment_id, amount_in_paise)
            return {
                "id": rfnd_id,
                "entity": "refund",
                "amount": int(amount_in_paise),
                "currency": "INR",
                "payment_id": clean_payment_id,
                "notes": safe_notes,
                "receipt": payload.get("receipt"),
                "status": "processed",
                "speed_requested": payload["speed"],
                "speed_processed": payload["speed"],
                "simulated_test_mode": True,
            }

        try:
            with httpx.Client(timeout=12.0) as client:
                res = client.post(
                    f"{RAZORPAY_API_BASE}/payments/{clean_payment_id}/refund",
                    auth=(self.key_id, self.key_secret),
                    json=payload,
                )
        except Exception as net_err:
            logger.error("Network error calling Razorpay refund API for %s: %s", clean_payment_id, net_err)
            raise RazorpayServiceError(f"Unable to reach Razorpay Refund API: {net_err}", status_code=503, gateway_code="GATEWAY_UNREACHABLE")

        if res.status_code in (200, 201):
            data = res.json()
            logger.info("Created Razorpay TEST refund %s for payment %s (status=%s)", data.get("id"), clean_payment_id, data.get("status"))
            return data

        err_msg = f"Razorpay rejected refund (HTTP {res.status_code})"
        err_code = None
        try:
            err_body = res.json().get("error") or {}
            err_code = err_body.get("code")
            desc = err_body.get("description") or err_body.get("reason")
            if desc:
                err_msg = f"Razorpay refund error: {desc}"
        except Exception:
            pass
        logger.warning("Razorpay refund failed for %s: HTTP %s - %s", clean_payment_id, res.status_code, err_msg)
        raise RazorpayServiceError(err_msg, status_code=400 if res.status_code < 500 else 502, gateway_code=err_code)

    def fetch_refund(self, razorpay_refund_id: str) -> Dict[str, Any]:
        """Queries Razorpay API for an existing refund status."""
        self._validate_mode()
        clean_id = (razorpay_refund_id or "").strip()
        if clean_id.startswith("rfnd_test_"):
            return {"id": clean_id, "entity": "refund", "status": "processed", "currency": "INR"}
        try:
            with httpx.Client(timeout=8.0) as client:
                res = client.get(
                    f"{RAZORPAY_API_BASE}/refunds/{clean_id}",
                    auth=(self.key_id, self.key_secret),
                )
                if res.status_code == 200:
                    return res.json()
        except Exception as net_err:
            raise RazorpayServiceError(f"Unable to fetch refund from Razorpay: {net_err}", status_code=503)
        raise RazorpayServiceError(f"Refund '{clean_id}' not found on Razorpay", status_code=404)

razorpay_service = RazorpayService()

