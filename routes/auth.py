from flask import Blueprint, render_template, request, redirect, url_for, session, jsonify
from datetime import datetime, timedelta, timezone
import re
from werkzeug.security import generate_password_hash
from bson.objectid import ObjectId
from pymongo import ReturnDocument
import secrets
import requests

from extensions import get_db, get_user
from services.deletion_service import ACTIVE_FILE
from services.request_limits import allow_requests
from config import PHONE_EMAIL_CLIENT_ID, PHONE_EMAIL_BASE_URL

auth_bp = Blueprint('auth', __name__)
OTP_ATTEMPTS = 5


def send_allowed(phone):
    return (
        allow_requests('otp-send-ip', request.remote_addr, 60, 3600)
        and allow_requests('otp-send-cooldown', phone, 1, 60)
        and allow_requests('otp-send-phone', phone, 6, 3600)
    )


def send_code(country, phone):
    try:
        response = requests.post(f'{PHONE_EMAIL_BASE_URL}/submit-login', data={
            'phone_country': country,
            'phone_no': phone,
            'client_id': PHONE_EMAIL_CLIENT_ID,
            'redirect_url': 'http://localhost:5000/',
        }, timeout=(4, 12))
        return response.cookies.get_dict() if response.status_code == 200 else None
    except requests.RequestException:
        return None


def challenge_query():
    return {
        '_id': session.get('login_challenge'),
        'expires_at': {'$gt': datetime.now(timezone.utc)},
    }


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        phone = request.form.get('phone')
        country = request.form.get('country', '+91')
        intent = request.form.get('intent')
        template = 'login_existing.html' if intent == 'sign-in' else 'login.html'
        name = (request.form.get('name') or '').strip()
        password = request.form.get('password')
        
        if (
            not re.fullmatch(r'\+[1-9][0-9]{0,3}', country)
            or not re.fullmatch(r'[0-9]{10,14}', phone or '')
            or len(country + phone) > 16
        ):
            return render_template(template, error="Please enter a valid phone number."), 400
        if len(name) > 100 or (password and len(password) > 128):
            return render_template(template, error="Your name or password is too long."), 400
            
        full_phone = f"{country}{phone}"
        if not send_allowed(full_phone):
            return render_template(template, error="Too many code requests. Please try again later."), 429

        cookies = send_code(country, phone)
        if cookies is None:
            return render_template(template, error="Failed to send OTP. Please try again."), 502

        challenges = get_db().login_challenges
        challenges.delete_one({'_id': session.get('login_challenge')})
        challenge_id = secrets.token_urlsafe(24)
        challenges.insert_one({
            '_id': challenge_id,
            'phone': phone,
            'full_phone': full_phone,
            'name': name,
            'password': generate_password_hash(password) if password else None,
            'country_code': country,
            'cookies': cookies,
            'expires_at': datetime.now(timezone.utc) + timedelta(minutes=10),
            'attempts': 0,
            'generation': 0,
        })
        session.pop('pending_login', None)
        session['login_challenge'] = challenge_id
        session['login_intent'] = 'sign-in' if intent == 'sign-in' else 'register'
        return render_template('login_otp.html', phone=full_phone)
    
    return render_template('login.html')


@auth_bp.route('/verify-otp', methods=['POST'])
def verify_otp():
    otp = request.form.get('otp')
    challenges = get_db().login_challenges
    query = challenge_query()
    pending = challenges.find_one(query)
    if not pending:
        return redirect(url_for('auth.login'))
    if not re.fullmatch(r'[0-9]{6}', otp or ''):
        return render_template('login_otp.html', phone=pending['full_phone'], error="Enter the six-digit code."), 400
    if (
        not allow_requests('otp-verify-ip', request.remote_addr, 120, 900)
        or not allow_requests('otp-verify-phone', pending['full_phone'], 15, 900)
    ):
        return render_template('login_otp.html', phone=pending['full_phone'], error="Too many attempts. Try again later."), 429
    reserved = challenges.find_one_and_update(
        {**query, 'attempts': {'$lt': OTP_ATTEMPTS}, 'generation': pending['generation']},
        {'$inc': {'attempts': 1}},
        return_document=ReturnDocument.AFTER,
    )
    if not reserved:
        return render_template('login_otp.html', phone=pending['full_phone'], error="Code limit reached. Request a new sign-in code."), 429

    try:
        verify_resp = requests.post(f"{PHONE_EMAIL_BASE_URL}/verify-login", data={
            "otp": otp,
            "client_id": PHONE_EMAIL_CLIENT_ID,
            "redirect_url": "http://localhost:5000/",
            "ue": "1",
            "flag_allow_auth_name": "0",
            "device": "", "business_name": "", "fname": "", "lname": ""
        }, cookies=reserved['cookies'], timeout=(4, 12))
        data = verify_resp.json()
    except (requests.RequestException, ValueError):
        return render_template('login_otp.html', phone=pending['full_phone'], error="Code verification is temporarily unavailable."), 502
    if verify_resp.status_code != 200 or not isinstance(data, dict) or data.get("flag") != 1:
        return render_template('login_otp.html', phone=pending['full_phone'], error="Invalid OTP"), 400
    pending = challenges.find_one_and_delete({**challenge_query(), 'generation': reserved['generation']})
    if not pending:
        return redirect(url_for('auth.login'))
    
    user = get_db().users.find_one({'phone': pending['full_phone']})
    if not user:
        user_id = get_db().users.insert_one({
            'phone': pending['full_phone'],
            'name': pending.get('name'),
            'password': pending.get('password'),
            'country': pending.get('country_code'),
            'plan': 'free_reg',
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
    
    anon_files = session.get('anon_files', [])
    session.clear()
    session.permanent = True
    session['user_id'] = str(user_id)
    if anon_files:
        try:
            file_oids = [ObjectId(fid) for fid in anon_files if ObjectId.is_valid(fid)]
            if file_oids:
                get_db().files.update_many(
                    {'_id': {'$in': file_oids}, 'user_id': None, **ACTIVE_FILE},
                    {'$set': {'user_id': user_id}}
                )
        except Exception as e:
            print(f"Error linking anonymous files: {e}")
            session['anon_files'] = anon_files
            
    return redirect(url_for('files.dashboard'))


@auth_bp.route('/resend-otp', methods=['POST'])
def resend_otp():
    challenges = get_db().login_challenges
    query = challenge_query()
    pending = challenges.find_one(query)
    if not pending:
        return jsonify({'success': False, 'message': 'No pending login'}), 400
        
    if pending['attempts'] >= OTP_ATTEMPTS:
        return jsonify({'success': False, 'message': 'Start a new sign-in to request a code.'}), 429
    if not send_allowed(pending['full_phone']):
        return jsonify({'success': False, 'message': 'Wait before requesting another code.'}), 429
    cookies = send_code(pending['country_code'], pending['phone'])
    if cookies is None:
        return jsonify({'success': False, 'message': 'Failed to resend OTP.'}), 502
    result = challenges.update_one(
        {**challenge_query(), 'generation': pending['generation']},
        {'$set': {'cookies': cookies}, '$inc': {'generation': 1}},
    )
    if not result.matched_count:
        return jsonify({'success': False, 'message': 'Start a new sign-in to request a code.'}), 400
    return jsonify({'success': True, 'message': 'OTP resent successfully'})


@auth_bp.route('/login-existing')
def login_existing():
    return render_template('login_existing.html')


@auth_bp.post('/logout')
def logout():
    session.clear()
    return redirect(url_for('files.index'))
