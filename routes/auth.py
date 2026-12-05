from flask import Blueprint, render_template, request, redirect, url_for, session, jsonify
from werkzeug.security import generate_password_hash
from datetime import datetime
from bson.objectid import ObjectId
import secrets
import requests

from extensions import get_db, get_user
from config import PHONE_EMAIL_CLIENT_ID, PHONE_EMAIL_BASE_URL

auth_bp = Blueprint('auth', __name__)


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        phone = request.form.get('phone')
        country = request.form.get('country', '+91')
        intent = request.form.get('intent')
        template = 'login_existing.html' if intent == 'sign-in' else 'login.html'
        name = request.form.get('name')
        password = request.form.get('password')
        
        if not phone or len(phone) < 10 or not phone.isdigit():
            return render_template(template, error="Please enter a valid 10-digit phone number.")
            
        full_phone = f"{country}{phone}"
        
        # Send OTP via Phone.Email
        send_resp = requests.post(f"{PHONE_EMAIL_BASE_URL}/submit-login", data={
            "phone_country": country,
            "phone_no": phone,
            "client_id": PHONE_EMAIL_CLIENT_ID,
            "redirect_url": "http://localhost:5000/" # Required by API
        })
        
        if send_resp.status_code != 200:
            return render_template(template, error="Failed to send OTP. Please try again.")
        
        session['pending_login'] = {
            'phone': phone,
            'full_phone': full_phone,
            'name': name,
            'password': generate_password_hash(password) if password else None,
            'country_code': country,
            'intent': intent,
            'cookies': send_resp.cookies.get_dict()
        }
        return render_template('login_otp.html', phone=full_phone)
    
    return render_template('login.html')


@auth_bp.route('/verify-otp', methods=['POST'])
def verify_otp():
    otp = request.form.get('otp')
    pending = session.get('pending_login')
    
    if not pending:
        return redirect(url_for('auth.login'))
        
    verify_resp = requests.post(f"{PHONE_EMAIL_BASE_URL}/verify-login", data={
        "otp": otp,
        "client_id": PHONE_EMAIL_CLIENT_ID,
        "redirect_url": "http://localhost:5000/",
        "ue": "1",
        "flag_allow_auth_name": "0",
        "device": "", "business_name": "", "fname": "", "lname": ""
    }, cookies=pending.get('cookies', {}))
    
    try:
        data = verify_resp.json()
    except Exception:
        return render_template('login_otp.html', phone=pending['full_phone'], error="Invalid response from server")
        
    if data.get("flag") != 1:
        return render_template('login_otp.html', phone=pending['full_phone'], error="Invalid OTP")
    
    user = get_db().users.find_one({'phone': pending['full_phone']})
    if not user:
        user_id = get_db().users.insert_one({
            'phone': pending['full_phone'],
            'name': pending.get('name'),
            'password': pending.get('password'),
            'country': pending.get('country_code'),
            'plan': 'free_reg',
            'used_storage': 0,
            'role': 'user',
            'created_at': datetime.utcnow(),
            'api_key': secrets.token_urlsafe(16)
        }).inserted_id
    else:
        update_fields = {}
        if pending.get('name'):
            update_fields['name'] = pending['name']
        if pending.get('country_code'):
            update_fields['country'] = pending['country_code']
            
        if update_fields:
            get_db().users.update_one({'_id': user['_id']}, {'$set': update_fields})
        user_id = user['_id']
    
    session['user_id'] = str(user_id)
    session.pop('pending_login', None)
    
    anon_files = session.get('anon_files', [])
    if anon_files:
        try:
            file_oids = [ObjectId(fid) for fid in anon_files if ObjectId.is_valid(fid)]
            if file_oids:
                claimed_files = list(get_db().files.find({'_id': {'$in': file_oids}, 'user_id': None}))
                claimed_size = sum(f.get('size', 0) for f in claimed_files)
                
                get_db().files.update_many(
                    {'_id': {'$in': file_oids}, 'user_id': None},
                    {'$set': {'user_id': user_id}}
                )
                get_db().users.update_one({'_id': user_id}, {'$inc': {'used_storage': claimed_size}})
            session.pop('anon_files', None)
        except Exception as e:
            print(f"Error linking anonymous files: {e}")
            
    return redirect(url_for('files.dashboard'))


@auth_bp.route('/resend-otp', methods=['POST'])
def resend_otp():
    pending = session.get('pending_login')
    if not pending:
        return jsonify({'success': False, 'message': 'No pending login'}), 400
        
    country = pending['country_code']
    phone = pending['phone']
    
    send_resp = requests.post(f"{PHONE_EMAIL_BASE_URL}/submit-login", data={
        "phone_country": country,
        "phone_no": phone,
        "client_id": PHONE_EMAIL_CLIENT_ID,
        "redirect_url": "http://localhost:5000/"
    })
    
    if send_resp.status_code == 200:
        pending['cookies'] = send_resp.cookies.get_dict()
        session['pending_login'] = pending
        return jsonify({'success': True, 'message': 'OTP resent successfully'})
    return jsonify({'success': False, 'message': 'Failed to resend OTP'}), 500


@auth_bp.route('/login-existing')
def login_existing():
    return render_template('login_existing.html')


@auth_bp.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('files.index'))
