"""Razorpay payment utility."""
import hmac
import hashlib
import logging
from flask import current_app

logger = logging.getLogger('tcp.payments')


def get_razorpay_client():
    """Return an authenticated Razorpay client, or None if not configured."""
    key_id     = current_app.config.get('RAZORPAY_KEY_ID', '')
    key_secret = current_app.config.get('RAZORPAY_KEY_SECRET', '')
    if not key_id or not key_secret:
        return None
    try:
        import razorpay
        return razorpay.Client(auth=(key_id, key_secret))
    except Exception as e:
        logger.error('Razorpay client init failed: %s', e)
        return None


def create_razorpay_order(amount_inr: float, receipt: str, notes: dict = None):
    """
    Create a Razorpay order.
    amount_inr: amount in INR (e.g. 5.00)
    Returns (order_id, key_id) or (None, None) on failure / not configured.
    """
    client = get_razorpay_client()
    if not client:
        # Razorpay not configured — return dummy values for dev/test
        logger.warning('Razorpay not configured — using dummy order')
        return 'dummy_order_' + receipt, ''

    try:
        order = client.order.create({
            'amount': int(amount_inr * 100),   # Razorpay expects paise
            'currency': 'INR',
            'receipt': receipt[:40],            # max 40 chars
            'notes': notes or {},
        })
        return order['id'], current_app.config.get('RAZORPAY_KEY_ID', '')
    except Exception as e:
        logger.error('Razorpay order creation failed: %s', e)
        return None, None


def verify_razorpay_signature(order_id: str, payment_id: str, signature: str) -> bool:
    """Verify Razorpay webhook/payment signature."""
    key_secret = current_app.config.get('RAZORPAY_KEY_SECRET', '')
    if not key_secret:
        # Dev mode — accept all
        return True
    try:
        body = f'{order_id}|{payment_id}'
        expected = hmac.new(key_secret.encode(), body.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)
    except Exception as e:
        logger.error('Signature verification failed: %s', e)
        return False
