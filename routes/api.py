from functools import wraps
import secrets

from flask import Blueprint, render_template, request, redirect, url_for, jsonify, g
from bson.objectid import ObjectId

from extensions import get_db, get_user, refresh_user_plan, csrf
from config import PLANS
from utils.helpers import format_size
from services.deletion_service import ACTIVE_FILE, queue_file_deletions
from services.file_service import process_upload_core, file_usage
from services.request_limits import allow_requests

api_bp = Blueprint('api', __name__)

def api_key_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        api_key = request.headers.get('x-api-key')
        if not api_key:
            return jsonify({'error': 'Missing x-api-key header'}), 401
        
        user = get_db().users.find_one({'api_key': api_key})
        if not user:
            return jsonify({'error': 'Invalid API Key'}), 401
            
        g.api_user = refresh_user_plan(user)
        if not g.api_user:
            return jsonify({'error': 'Invalid API Key'}), 401
        plan = PLANS.get(g.api_user.get('plan'), PLANS['free_reg'])
        limit = plan['daily_api_requests']
        if limit != float('inf') and not allow_requests('developer-api', g.api_user['_id'], limit, 86400):
            return jsonify({'error': 'Daily API request limit reached.'}), 429
        return f(*args, **kwargs)
    return decorated_function


@api_bp.route('/developers')
def developers():
    user = get_user()
    if not user:
        return redirect(url_for('auth.login'))
    return render_template('developers.html', api_key=user.get('api_key'))


@api_bp.route('/api/regenerate-key', methods=['POST'])
def regenerate_api_key():
    user = get_user()
    if not user:
        return jsonify({'error': 'Login required'}), 401
        
    new_key = secrets.token_urlsafe(32)
    get_db().users.update_one({'_id': user['_id']}, {'$set': {'api_key': new_key}})
    
    return jsonify({'success': True, 'api_key': new_key})


#REST API V1
@api_bp.route('/api/v1/upload', methods=['POST'])
@csrf.exempt
@api_key_required
def api_upload():
    user = g.api_user
    plan = PLANS.get(user.get('plan'), PLANS['free_reg'])
    request.upload_limit = plan['max_file_size'] + 1024 * 1024
    
    if 'file' not in request.files:
        return jsonify({'error': 'No file part'}), 400
    file = request.files['file']
    
    res_data, status_code = process_upload_core(file, user)
    
    if status_code == 200:
        file_id = res_data['file_id']
        file_url = url_for('files.view_file_route', file_id=file_id, _external=True)
        download_url = url_for('files.proxy_file', file_id=file_id, _external=True)
        return jsonify({
            'success': True,
            'file': {
                'id': file_id,
                'name': file.filename,
                'url': file_url,
                'download_url': download_url
            }
        }), 200
    return jsonify(res_data), status_code


@api_bp.route('/api/v1/list', methods=['GET'])
@csrf.exempt
@api_key_required
def api_list_files():
    user = g.api_user
    
    limit = request.args.get('limit', 50, type=int)
    skip = request.args.get('skip', 0, type=int)
    if not 1 <= limit <= 100 or not 0 <= skip <= 100_000:
        return jsonify({'error': 'Use a limit between 1 and 100 and a nonnegative skip up to 100000.'}), 400
    
    files_cursor = get_db().files.find({'user_id': user['_id'], **ACTIVE_FILE}).sort('upload_date', -1).skip(skip).limit(limit)
    
    files_out = []
    for f in files_cursor:
        files_out.append({
            'id': str(f['_id']),
            'filename': f['filename'],
            'size': f['size'],
            'upload_date': f['upload_date'].isoformat(),
            'url': url_for('files.view_file_route', file_id=str(f['_id']), _external=True),
            'download_url': url_for('files.proxy_file', file_id=str(f['_id']), _external=True)
        })
        
    return jsonify({'success': True, 'count': len(files_out), 'files': files_out})


@api_bp.route('/api/v1/delete/<file_id>', methods=['DELETE'])
@csrf.exempt
@api_key_required
def api_delete_file(file_id):
    user = g.api_user

    if not ObjectId.is_valid(file_id):
        return jsonify({'error': 'File not found'}), 404

    library = get_db().files
    file = library.find_one({'_id': ObjectId(file_id), 'user_id': user['_id'], **ACTIVE_FILE}, {'_id': 1})
    if not file:
        return jsonify({'error': 'File not found'}), 404

    queue_file_deletions(library, {'_id': file['_id']})
    return jsonify({'success': True, 'message': 'File deleted'}), 202


@api_bp.route('/api/v1/files/<file_id>', methods=['GET'])
@csrf.exempt
@api_key_required
def api_get_file(file_id):
    user = g.api_user

    if not ObjectId.is_valid(file_id):
        return jsonify({'error': 'File not found'}), 404

    file = get_db().files.find_one({'_id': ObjectId(file_id), 'user_id': user['_id'], **ACTIVE_FILE})
    if not file:
        return jsonify({'error': 'File not found'}), 404
        
    return jsonify({
        'success': True,
        'file': {
            'id': str(file['_id']),
            'filename': file['filename'],
            'size': file['size'],
            'upload_date': file['upload_date'].isoformat(),
            'mime_type': file['mime_type'],
            'views': file.get('views', 0),
            'likes': file.get('likes', 0),
            'url': url_for('files.view_file_route', file_id=str(file['_id']), _external=True),
            'download_url': url_for('files.proxy_file', file_id=str(file['_id']), _external=True)
        }
    })


@api_bp.route('/api/v1/me', methods=['GET'])
@csrf.exempt
@api_key_required
def api_get_user_info():
    user = g.api_user
    
    # Calculate Usage
    usage, count = file_usage(get_db().files, {'user_id': user['_id']})
    
    plan_name = user.get('plan', 'free_reg')
    plan = PLANS.get(plan_name, PLANS['free_reg'])
    storage_limit = plan.get('total_storage')
    unlimited = storage_limit == float('inf')
    
    return jsonify({
        'success': True,
        'user': {
            'name': user.get('name'),
            'plan': plan_name,
            'usage': {
                'bytes': usage,
                'formatted': format_size(usage),
                'files_count': count
            },
            'limits': {
                'storage': None if unlimited else storage_limit,
                'storage_formatted': format_size(storage_limit) if storage_limit is not None else None,
                'max_file_size': plan['max_file_size']
            }
        }
    })
