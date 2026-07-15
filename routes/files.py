import re
import math
from datetime import datetime

from flask import Blueprint, render_template, request, redirect, url_for, session, jsonify, Response, stream_with_context
from bson.objectid import ObjectId
import requests

from extensions import get_db, get_user
from config import PLANS
from utils.helpers import format_size
from services.file_service import (
    process_upload_core, delete_file_from_storage,
    UPLOAD_STATUSES, UPLOAD_STATUSES_LOCK, clean_old_statuses
)

files_bp = Blueprint('files', __name__)


# --- Index ---

@files_bp.route('/')
def index():
    return render_template('index.html')


# --- Dashboard ---

@files_bp.route('/dashboard')
def dashboard():
    user = get_user()
    if not user:
        return redirect(url_for('auth.login'))
    
    # Pagination Logic
    page = request.args.get('page', 1, type=int)
    per_page = 15
    skip = (page - 1) * per_page
    
    # Get total count for pagination
    total_files = get_db().files.count_documents({'user_id': user['_id']})
    total_pages = math.ceil(total_files / per_page)
    
    # Get paginated files
    files = list(get_db().files.find({'user_id': user['_id']})
                 .sort('upload_date', -1)
                 .skip(skip)
                 .limit(per_page))
    
    # Calculate usage (Total usage, not just for this page)
    used_storage = max(0, user.get('used_storage', 0))
    
    # Check plan limits
    plan = PLANS.get(user.get('plan', 'free_reg'), PLANS['free_reg'])
    storage_percentage = 0
    if plan['total_storage'] and plan['total_storage'] != float('inf'):
        storage_percentage = min(100, (used_storage / plan['total_storage']) * 100)
        
    return render_template('dashboard.html', files=files, used_storage=used_storage, 
                           total_storage=plan['total_storage'], storage_percentage=storage_percentage, plan=plan,
                           current_page=page, total_pages=total_pages)


# --- Upload ---

@files_bp.route('/upload', methods=['POST'])
def upload_file():
    user = get_user()
    
    if 'file' not in request.files:
        return jsonify({'error': 'No file part'}), 400
        
    file = request.files['file']
    task_id = request.args.get('task_id')
    
    res_data, status_code = process_upload_core(file, user, task_id)
    
    if status_code == 200 and not user:
        anon_files = session.get('anon_files', [])
        anon_files.append(res_data['file_id'])
        session['anon_files'] = anon_files
        
    return jsonify(res_data), status_code


@files_bp.route('/upload-status/<task_id>')
def upload_status_route(task_id):
    clean_old_statuses()
    with UPLOAD_STATUSES_LOCK:
        status = UPLOAD_STATUSES.get(task_id, {'status': 'not_started'})
    return jsonify(status)


# --- Files ---

@files_bp.route('/files')
def my_files():
    if not get_user():
        return redirect(url_for('auth.login'))
    return redirect(url_for('files.dashboard'))


@files_bp.route('/delete/<file_id>', methods=['POST'])
def delete_file(file_id):
    user = get_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    
    file = get_db().files.find_one({'_id': ObjectId(file_id)})
    if not file:
        return jsonify({'error': 'File not found'}), 404
        
    if file.get('user_id') != user['_id'] and user.get('role') != 'admin':
        return jsonify({'error': 'Unauthorized'}), 403
        
    # Delete from Telegram (consolidated logic)
    delete_file_from_storage(file)

    # Delete from DB
    get_db().files.delete_one({'_id': ObjectId(file_id)})
    
    # Update used_storage
    if file.get('user_id'):
        get_db().users.update_one({'_id': file['user_id']}, {'$inc': {'used_storage': -file.get('size', 0)}})
    
    return jsonify({'success': True, 'message': 'File deleted'})


# --- Proxy / Streaming ---

# Cache for Telegram Links to speed up proxy
# Format: {file_id: (link, timestamp)}
LINK_CACHE = {}
CACHE_TTL = 3000 # 50 minutes (Telegram links usually expire in 1h)


@files_bp.route('/proxy/<file_id>')
def proxy_file(file_id):
    file = get_db().files.find_one({'_id': ObjectId(file_id)})
    if not file:
        return "File not found", 404
        
    file_size = file.get('size', 0)
    mime_type = file.get('mime_type', 'application/octet-stream')
    
    # Parse Range Header
    range_header = request.headers.get('Range', None)
    byte1, byte2 = 0, None
    
    if range_header:
        match = re.search(r'(\d+)-(\d*)', range_header)
        if match:
            groups = match.groups()
            if groups[0]: byte1 = int(groups[0])
            if groups[1]: byte2 = int(groups[1])
            
    if byte2 is None:
        byte2 = file_size - 1
        
    if byte1 > byte2 or byte1 < 0 or byte2 >= file_size:
        return Response("Range Not Satisfiable", status=416, headers={'Content-Range': f'bytes */{file_size}'})
        
    # Limit max range to 50MB to prevent abuse (DOS)
    if byte2 - byte1 > 50 * 1024 * 1024:
        byte2 = byte1 + 50 * 1024 * 1024
        
    length = byte2 - byte1 + 1
    
    # Determine Parts
    parts = file.get('telegram_parts', [])
    if not parts and file.get('telegram_id'):
        parts = [{'file_id': file['telegram_id']}]
        
    CHUNK_SIZE = 19 * 1024 * 1024
    
    # Identify which single chunk contains the start byte
    chunk_idx = byte1 // CHUNK_SIZE
    
    if chunk_idx >= len(parts):
        # Requested range is out of bounds
        return Response("Range Not Satisfiable", status=416, headers={'Content-Range': f'bytes */{file_size}'})
        
    part = parts[chunk_idx]
    tg_id = part.get('file_id')
    
    if not tg_id:
        return "File part missing", 500

    # Calculate boundaries for THIS response
    chunk_start_global = chunk_idx * CHUNK_SIZE
    chunk_end_global = min(file_size - 1, (chunk_idx + 1) * CHUNK_SIZE - 1)
    
    response_start = byte1
    response_end = chunk_end_global 
    
    length = response_end - response_start + 1
    
    # Get Link
    from utils.storage import TelegramStorage
    storage = TelegramStorage()
    
    # Cache Lookup
    cached = LINK_CACHE.get(tg_id)
    current_time = datetime.utcnow().timestamp()
    
    link = None
    if cached and (current_time - cached[1] < CACHE_TTL):
        link = cached[0]
    
    if not link:
        link = storage.get_file_link(tg_id)
        if link:
            LINK_CACHE[tg_id] = (link, current_time)
    
    if not link:
        return "File unavailable", 404
        
    # Request partial content from Telegram
    # relative start within the chunk
    local_start = response_start - chunk_start_global
    
    # We ask Telegram for the rest of this specific file part
    headers = {"Range": f"bytes={local_start}-"}
    
    try:
        req = requests.get(link, stream=True, headers=headers)
    except Exception as e:
        return f"Upstream Error: {e}", 502

    resp = Response(stream_with_context(req.iter_content(chunk_size=1024 * 1024)), 
                    status=206, 
                    content_type=mime_type,
                    direct_passthrough=True)
                    
    resp.headers.add('Content-Range', f'bytes {response_start}-{response_end}/{file_size}')
    resp.headers.add('Accept-Ranges', 'bytes')
    resp.headers.add('Content-Length', str(length))
    return resp


# --- View / Like ---

@files_bp.route('/view/<file_id>')
def view_file_route(file_id):
    file = get_db().files.find_one({'_id': ObjectId(file_id)})
    if not file:
        return "File not found", 404
        
    # Generate Proxy Link
    proxy_link = url_for('files.proxy_file', file_id=file_id, _external=True)
    
    # View increment is now handled by client-side JS to prevent spam
    
    return render_template('view.html', file=file, direct_link=proxy_link)


@files_bp.route('/view/<file_id>/inc', methods=['POST'])
def increment_views(file_id):
    get_db().files.update_one({'_id': ObjectId(file_id)}, {'$inc': {'views': 1}})
    return jsonify({'success': True})


@files_bp.route('/like/<file_id>', methods=['POST'])
def like_file(file_id):
    result = get_db().files.update_one({'_id': ObjectId(file_id)}, {'$inc': {'likes': 1}})
    if result.modified_count > 0:
        new_count = get_db().files.find_one({'_id': ObjectId(file_id)})['likes']
        return jsonify({'success': True, 'likes': new_count})
    return jsonify({'error': 'File not found'}), 404


# --- Admin ---

@files_bp.route('/admin')
def admin_panel():
    user = get_user()
    if not user or user.get('role') != 'admin':
        return redirect(url_for('files.dashboard'))
        
    # Stats
    stats = {
        'users': get_db().users.count_documents({}),
        'files': get_db().files.count_documents({}),
        'storage': sum(f['size'] for f in get_db().files.find({}, {'size': 1}))
    }
    
    # Recent Files
    recent_files = list(get_db().files.find().sort('upload_date', -1).limit(50))
    
    # Enrich with usernames
    for f in recent_files:
        if f.get('user_id'):
            u = get_db().users.find_one({'_id': f['user_id']}, {'name': 1})
            f['user_name'] = u['name'] if u else 'Unknown'
        else:
            f['user_name'] = 'Anonymous'
            
    return render_template('admin.html', stats=stats, recent_files=recent_files)
