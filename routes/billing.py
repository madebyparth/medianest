from flask import Blueprint, render_template, request, jsonify
from datetime import datetime, timedelta

from extensions import get_db, get_user
from config import RAZORPAY_KEY, RAZORPAY_SECRET

billing_bp = Blueprint('billing', __name__)


@billing_bp.route('/billing')
def billing():
    return render_template('billing.html', key=RAZORPAY_KEY)


@billing_bp.route('/api/create-order', methods=['POST'])
def create_order():
    user = get_user()
    if not user:
        return jsonify({'error': 'Login required'}), 401
        
    try:
        import razorpay
        client = razorpay.Client(auth=(RAZORPAY_KEY, RAZORPAY_SECRET))
        
        # Determine Currency from Request Override (Client IP) OR User Profile
        req_data = request.get_json(silent=True) or {}
        client_country_code = req_data.get('country_code')
        
        if client_country_code:
            is_india = (client_country_code == 'IN')
        else:
            country_code = user.get('country', '+91')
            is_india = country_code.startswith('+91')
        
        # Check if user has had premium before (for intro offer)
        is_renewal = user.get('had_premium', False)
        
        if is_india:
            currency = "INR"
            # 99 for first month, 299 afterwards
            amount = 29900 if is_renewal else 9900 
        else:
            currency = "USD"
            # $1.49 first month, $3.99 afterwards (Approx conversion)
            amount = 399 if is_renewal else 149
            
        data = {
            "amount": amount,
            "currency": currency,
            "receipt": str(user['_id']),
            "payment_capture": 1
        }
        order = client.order.create(data=data)
        return jsonify(order)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@billing_bp.route('/api/verify-payment', methods=['POST'])
def verify_payment():
    user = get_user()
    if not user:
        return jsonify({'error': 'Login required'}), 401
    
    data = request.json
    try:
        import razorpay
        client = razorpay.Client(auth=(RAZORPAY_KEY, RAZORPAY_SECRET))
        
        # Verify signature
        params_dict = {
            'razorpay_order_id': data['razorpay_order_id'],
            'razorpay_payment_id': data['razorpay_payment_id'],
            'razorpay_signature': data['razorpay_signature']
        }
        client.utility.verify_payment_signature(params_dict)
        
        # Check current premium_until
        now = datetime.utcnow()
        premium_until = user.get('premium_until')
        
        if premium_until and premium_until > now:
            new_expiry = premium_until + timedelta(days=30)
        else:
            new_expiry = now + timedelta(days=30)
            
        # Update User Plan & History
        get_db().users.update_one({'_id': user['_id']}, {
            '$set': {
                'plan': 'premium', 
                'had_premium': True,
                'premium_until': new_expiry
            }
        })
        
        return jsonify({'success': True})
    except Exception as e:
        print(f"Payment Verification Failed: {e}")
        return jsonify({'error': 'Invalid payment signature'}), 400
