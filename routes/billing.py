from datetime import datetime, timezone
import re
import secrets

from flask import Blueprint, current_app, render_template, request, jsonify
from pymongo.errors import DuplicateKeyError

from extensions import get_db, get_user
from config import RAZORPAY_KEY, RAZORPAY_SECRET
from services.request_limits import allow_requests

billing_bp = Blueprint('billing', __name__)

# Razorpay expects amounts in the smallest unit of each currency.
PREMIUM_PRICES = {
    'INR': {'intro': 9900, 'renewal': 19900},
    'USD': {'intro': 149, 'renewal': 399},
}
TERM_MILLISECONDS = 30 * 24 * 60 * 60 * 1000


def billing_currency(user):
    return 'INR' if (user.get('phone') or user.get('country') or '').startswith('+91') else 'USD'


def checkout_data(order):
    return jsonify(id=order['order_id'], currency=order['currency'], amount=order['amount'])


@billing_bp.app_context_processor
def premium_price_labels():
    return {
        'premium_prices': {
            'INR': {term: f'₹{amount / 100:g}' for term, amount in PREMIUM_PRICES['INR'].items()},
            'USD': {term: f'${amount / 100:.2f}' for term, amount in PREMIUM_PRICES['USD'].items()},
        },
    }


@billing_bp.route('/billing')
def billing():
    user = get_user()
    return render_template('billing.html', key=RAZORPAY_KEY, currency=billing_currency(user or {}))


@billing_bp.route('/api/create-order', methods=['POST'])
def create_order():
    user = get_user()
    if not user:
        return jsonify({'error': 'Login required'}), 401
    if not RAZORPAY_KEY or not RAZORPAY_SECRET:
        return jsonify({'error': 'Checkout is unavailable.'}), 503

    try:
        import razorpay
        client = razorpay.Client(auth=(RAZORPAY_KEY, RAZORPAY_SECRET))
        orders = get_db().payment_orders
        currency = billing_currency(user)
        term = 'renewal' if user.get('had_premium') else 'intro'
        amount = PREMIUM_PRICES[currency][term]
        intro_id = f'intro:{user["_id"]}'
        if term == 'intro':
            existing = orders.find_one({'_id': intro_id})
            if existing:
                return checkout_data(existing)
        if not allow_requests('checkout-order', user['_id'], 8, 600):
            return jsonify({'error': 'Too many checkout attempts. Try again later.'}), 429

        remote = client.order.create(data={
            'amount': amount,
            'currency': currency,
            'receipt': secrets.token_hex(16),
        }, timeout=(4, 12))
        record = {
            '_id': intro_id if term == 'intro' else remote['id'],
            'order_id': remote['id'],
            'user_id': user['_id'],
            'amount': amount,
            'currency': currency,
            'created_at': datetime.now(timezone.utc),
        }
        try:
            orders.insert_one(record)
        except DuplicateKeyError:
            record = orders.find_one({'_id': record['_id'], 'user_id': user['_id']})
        return checkout_data(record)
    except Exception:
        current_app.logger.warning('Payment order creation failed.')
        return jsonify({'error': 'Checkout is temporarily unavailable. Try again.'}), 502


@billing_bp.route('/api/verify-payment', methods=['POST'])
def verify_payment():
    user = get_user()
    if not user:
        return jsonify({'error': 'Login required'}), 401
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'Invalid payment details.'}), 400

    order_id = data.get('razorpay_order_id')
    payment_id = data.get('razorpay_payment_id')
    signature = data.get('razorpay_signature')
    if not all(isinstance(value, str) and re.fullmatch(pattern, value) for value, pattern in (
        (order_id, r'order_[A-Za-z0-9]{1,50}'),
        (payment_id, r'pay_[A-Za-z0-9]{1,50}'),
        (signature, r'[0-9a-f]{64}'),
    )):
        return jsonify({'error': 'Invalid payment details.'}), 400

    db = get_db()
    order = db.payment_orders.find_one({
        '_id': {'$in': [order_id, f'intro:{user["_id"]}']},
        'order_id': order_id,
        'user_id': user['_id'],
    })
    if not order:
        return jsonify({'error': 'Payment order not found.'}), 404

    import razorpay
    try:
        client = razorpay.Client(auth=(RAZORPAY_KEY, RAZORPAY_SECRET))
        client.utility.verify_payment_signature({
            'razorpay_order_id': order['order_id'],
            'razorpay_payment_id': payment_id,
            'razorpay_signature': signature,
        })
        if order_id in user.get('redeemed_payment_orders', []):
            return jsonify(success=True)
        payment = client.payment.fetch(payment_id, timeout=(4, 12))
    except razorpay.errors.SignatureVerificationError:
        return jsonify({'error': 'Invalid payment signature.'}), 400
    except Exception:
        current_app.logger.warning('Payment verification service unavailable.')
        return jsonify({'error': 'Payment verification is temporarily unavailable. Try again.'}), 502

    if (
        payment.get('id') != payment_id
        or payment.get('order_id') != order_id
        or payment.get('amount') != order['amount']
        or payment.get('currency') != order['currency']
        or payment.get('amount_refunded', 0) != 0
    ):
        return jsonify({'error': 'Payment does not match this order.'}), 400
    if payment.get('status') != 'captured':
        return jsonify({'error': 'Payment capture is pending.'}), 409

    # Record fulfillment and extend the term in a single atomic update.
    now = datetime.now(timezone.utc)
    applied = db.users.update_one(
        {'_id': user['_id'], 'redeemed_payment_orders': {'$ne': order_id}},
        [{'$set': {
            'plan': 'premium',
            'had_premium': True,
            'premium_until': {'$add': [
                {'$max': [{'$ifNull': ['$premium_until', now]}, now]},
                TERM_MILLISECONDS,
            ]},
            'redeemed_payment_orders': {'$concatArrays': [
                {'$ifNull': ['$redeemed_payment_orders', []]}, [order_id],
            ]},
        }}],
    )
    if not applied.matched_count and not db.users.find_one(
        {'_id': user['_id'], 'redeemed_payment_orders': order_id}, {'_id': 1},
    ):
        return jsonify({'error': 'Payment could not be applied to this account.'}), 409
    return jsonify(success=True)
