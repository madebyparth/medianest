import re
from io import BytesIO
from itertools import chain
from threading import Lock
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from flask import Blueprint, abort, render_template, request, redirect, url_for, session, jsonify, Response
from bson.objectid import ObjectId

from extensions import get_db, get_user
from config import PLANS, SAFE_MEDIA_TYPES
from services.request_limits import allow_requests
from services.deletion_service import ACTIVE_FILE, queue_file_deletions
from utils.helpers import format_size
from utils.thumbnails import THUMBNAIL_FIELD, THUMBNAIL_SOURCE_LIMIT, make_thumbnail
from services.download_service import stream_file_zip
from services.media_service import MediaUnavailable, iter_file_bytes
from services.file_service import (
    process_upload_core, file_usage,
    UPLOAD_STATUSES, UPLOAD_STATUSES_LOCK, clean_old_statuses
)

files_bp = Blueprint('files', __name__)

DASHBOARD_PAGE_SIZE = 15

DASHBOARD_FILE_TYPES = {
    'image': 'Images',
    'video': 'Videos',
    'audio': 'Audio',
    'other': 'Other files',
}
DASHBOARD_SORTS = {
    'newest': ('Newest first', 'upload_date', -1),
    'oldest': ('Oldest first', 'upload_date', 1),
    'largest': ('Largest first', 'size', -1),
    'smallest': ('Smallest first', 'size', 1),
}
DASHBOARD_DATES = {
    '7': 'Last 7 days',
    '30': 'Last 30 days',
    '90': 'Last 90 days',
}

@files_bp.route('/')
def index():
    return render_template('index.html')

def usage_summary(library, user):
    used_storage, total_files = file_usage(library, {'user_id': user['_id']})
    plan = PLANS.get(user.get('plan', 'free_reg'), PLANS['free_reg'])
    total_storage = plan.get('total_storage')
    storage_percentage = None
    if total_storage and total_storage != float('inf'):
        storage_percentage = min(100, (used_storage / total_storage) * 100)
    return {
        'used_storage': used_storage,
        'used_storage_formatted': format_size(used_storage),
        'total_files': total_files,
        'storage_percentage': storage_percentage,
    }, total_storage


@files_bp.route('/dashboard')
def dashboard():
    user = get_user()
    if not user:
        return redirect(url_for('auth.login'))
    
    premium = user.get('plan') == 'premium'
    per_page = DASHBOARD_PAGE_SIZE
    library = get_db().files
    owner = {'user_id': user['_id'], **ACTIVE_FILE}
    query = owner.copy()
    filters = {}
    if premium:
        search = request.args.get('q', '').strip()[:120]
        file_type = request.args.get('type')
        uploaded = request.args.get('uploaded')
        sort = request.args.get('sort')
        if search:
            filters['q'] = search
            query['filename'] = {'$regex': re.escape(search), '$options': 'i'}
        if file_type in DASHBOARD_FILE_TYPES:
            filters['type'] = file_type
            mime = {'$regex': f'^{file_type}/', '$options': 'i'}
            if file_type == 'other':
                mime = {'$not': {'$regex': '^(image|video|audio)/', '$options': 'i'}}
            query['mime_type'] = mime
        if uploaded in DASHBOARD_DATES:
            filters['uploaded'] = uploaded
            query['upload_date'] = {'$gte': datetime.now(timezone.utc) - timedelta(days=int(uploaded))}
        if sort in DASHBOARD_SORTS and sort != 'newest':
            filters['sort'] = sort

    _, sort_field, direction = DASHBOARD_SORTS[filters.get('sort', 'newest')]
    summary, total_storage = usage_summary(library, user)
    used_storage = summary['used_storage']
    total_files = summary['total_files']
    storage_percentage = summary['storage_percentage']
    matching_files = library.count_documents(query) if query != owner else total_files
    total_pages = (matching_files + per_page - 1) // per_page
    page = min(max(1, request.args.get('page', 1, type=int)), max(1, total_pages))
    files = list(library.find(query, {'filename': 1, 'mime_type': 1, 'size': 1, 'upload_date': 1})
                 .sort([(sort_field, direction), ('_id', direction)])
                 .skip((page - 1) * per_page)
                 .limit(per_page))
        
    return render_template(
        'dashboard.html', files=files, used_storage=used_storage,
        total_storage=total_storage, storage_percentage=storage_percentage,
        total_files=total_files, matching_files=matching_files, current_page=page,
        total_pages=total_pages, premium=premium, filters=filters, filtered=query != owner,
        file_types=DASHBOARD_FILE_TYPES, sort_options=DASHBOARD_SORTS, date_options=DASHBOARD_DATES,
        thumbnail_limit=THUMBNAIL_SOURCE_LIMIT,
    )

@files_bp.route('/upload', methods=['POST'])
def upload_file():
    user = get_user()
    if not user and not allow_requests(
        'guest-uploads', request.remote_addr, PLANS['free_no_reg']['max_daily_uploads'], 86400,
    ):
        return jsonify({'error': 'Guest upload limit reached. Sign in or try again tomorrow.'}), 429
    
    if 'file' not in request.files:
        return jsonify({'error': 'No file part'}), 400
        
    file = request.files['file']
    task_id = request.args.get('task_id')
    if task_id and not re.fullmatch(r'[A-Za-z0-9_-]{16,100}', task_id):
        return jsonify({'error': 'Invalid upload reference.'}), 400
    cookie_token = session.get('csrf_token')
    task_key = (cookie_token, task_id) if cookie_token and task_id else None
    
    res_data, status_code = process_upload_core(file, user, task_key)
    
    if status_code == 200 and not user:
        anon_files = session.get('anon_files', [])
        anon_files.append(res_data['file_id'])
        session['anon_files'] = anon_files
        
    return jsonify(res_data), status_code


@files_bp.route('/upload-status/<task_id>')
def upload_status_route(task_id):
    clean_old_statuses()
    task_key = (session.get('csrf_token'), task_id)
    with UPLOAD_STATUSES_LOCK:
        status = UPLOAD_STATUSES.get(task_key, {'status': 'not_started'})
    return jsonify(status)

@files_bp.route('/files')
def my_files():
    if not get_user():
        return redirect(url_for('auth.login'))
    return redirect(url_for('files.dashboard'))


@files_bp.post('/files/download')
def download_files():
    user = get_user()
    if not user:
        abort(401)
    if user.get('plan') != 'premium':
        abort(403, description='Bulk downloads are available on Premium.')

    selection = request.form.getlist('file_ids')
    if not 1 <= len(selection) <= DASHBOARD_PAGE_SIZE or not all(map(ObjectId.is_valid, selection)):
        abort(400, description='Select files from the current page to download.')
    ids = list(dict.fromkeys(map(ObjectId, selection)))
    files = get_db().files.find(
        {'_id': {'$in': ids}, 'user_id': user['_id'], **ACTIVE_FILE},
        {'filename': 1, 'size': 1, 'telegram_id': 1, 'telegram_parts': 1},
    )
    by_id = {file['_id']: file for file in files}
    if len(by_id) != len(ids):
        abort(404, description='One or more selected files are no longer available.')
    if any(not isinstance(file.get('size'), int) or file['size'] < 0 for file in by_id.values()):
        abort(502, description='A selected file could not be retrieved.')

    archive = stream_file_zip(by_id[file_id] for file_id in ids)
    try:
        first = next(archive)
    except MediaUnavailable:
        abort(502, description='A selected file could not be retrieved. Try again.')

    response = Response(
        chain((first,), archive),
        mimetype='application/zip',
        headers={
            'Content-Disposition': 'attachment; filename="MediaNest-files.zip"',
            'Cache-Control': 'private, no-store',
            'X-Accel-Buffering': 'no',
        },
    )
    response.call_on_close(archive.close)
    return response


@files_bp.post('/files/delete')
def delete_selected_files():
    user = get_user()
    if not user:
        return jsonify({'error': 'Login required.'}), 401
    if user.get('plan') != 'premium':
        return jsonify({'error': 'Bulk deletion is available on Premium.'}), 403

    body = request.get_json(silent=True)
    selected = body.get('file_ids') if isinstance(body, dict) else None
    if not isinstance(selected, list) or not 1 <= len(selected) <= DASHBOARD_PAGE_SIZE:
        return jsonify({'error': 'Select files on the current page.'}), 400
    if not all(isinstance(file_id, str) and ObjectId.is_valid(file_id) for file_id in selected):
        return jsonify({'error': 'Invalid file selection.'}), 400

    ids = list(dict.fromkeys(map(ObjectId, selected)))
    library = get_db().files
    scope = {'_id': {'$in': ids}, 'user_id': user['_id'], **ACTIVE_FILE}
    result = queue_file_deletions(library, scope)
    if not result.matched_count:
        return jsonify({'error': 'Some files are no longer available. Refresh and try again.'}), 404
    summary, _ = usage_summary(library, user)
    return jsonify({
        'success': True,
        'message': 'Files deleted',
        'deleted': result.matched_count,
        'missing': len(ids) - result.matched_count,
        **summary,
    }), 202


@files_bp.route('/delete/<file_id>', methods=['POST'])
def delete_file(file_id):
    user = get_user()
    if not user:
        return jsonify({'error': 'Unauthorized'}), 401
    
    if not ObjectId.is_valid(file_id):
        return jsonify({'error': 'File not found'}), 404
    library = get_db().files
    file = library.find_one({'_id': ObjectId(file_id), **ACTIVE_FILE}, {'user_id': 1})
    if not file:
        return jsonify({'error': 'File not found'}), 404
        
    if file.get('user_id') != user['_id'] and user.get('role') != 'admin':
        return jsonify({'error': 'Unauthorized'}), 403
        
    result = queue_file_deletions(library, {'_id': file['_id']})
    if not result.matched_count:
        return jsonify({'error': 'File not found'}), 404
    payload = {'success': True, 'message': 'File deleted'}
    if file.get('user_id') == user['_id']:
        summary, _ = usage_summary(library, user)
        payload.update(summary)
    return jsonify(payload), 202


MEDIA_MAX_AGE = 600
THUMBNAIL_MAX_AGE = 86400
MAX_RANGE_SIZE = 50 * 1024 * 1024
thumbnail_locks = tuple(Lock() for _ in range(32))


@files_bp.route('/thumbnail/<file_id>.webp')
def file_thumbnail(file_id):
    if not ObjectId.is_valid(file_id):
        return Response(status=404)

    file_key = ObjectId(file_id)
    library = get_db().files
    projection = {
        'mime_type': 1, 'size': 1, THUMBNAIL_FIELD: 1,
        'telegram_id': 1, 'telegram_parts': 1,
    }
    lookup = {'_id': file_key, **ACTIVE_FILE}
    file = library.find_one(lookup, projection)
    if not file or not (file.get('mime_type') or '').startswith('image/'):
        return Response(status=404)
    if not 0 < file.get('size', 0) <= THUMBNAIL_SOURCE_LIMIT:
        return Response(status=404)

    if THUMBNAIL_FIELD not in file:
        # Old records get a preview once. Recheck after waiting for a concurrent request.
        with thumbnail_locks[hash(file_key) % len(thumbnail_locks)]:
            file = library.find_one(lookup, projection)
            if not file:
                return Response(status=404)
            if THUMBNAIL_FIELD not in file:
                try:
                    with BytesIO() as source:
                        for block in iter_file_bytes(file, 0, file['size']):
                            source.write(block)
                        file[THUMBNAIL_FIELD] = make_thumbnail(source)
                except MediaUnavailable:
                    return Response(status=502)

                library.update_one(
                    {**lookup, THUMBNAIL_FIELD: {'$exists': False}},
                    {'$set': {THUMBNAIL_FIELD: file[THUMBNAIL_FIELD]}},
                )

    if not file[THUMBNAIL_FIELD]:
        return Response(status=404)
    response = Response(file[THUMBNAIL_FIELD], mimetype='image/webp')
    response.cache_control.private = True
    response.cache_control.max_age = THUMBNAIL_MAX_AGE
    response.add_etag()
    return response.make_conditional(request)


@files_bp.route('/proxy/<file_id>')
def proxy_file(file_id):
    if not ObjectId.is_valid(file_id):
        return 'File not found', 404
    file = get_db().files.find_one(
        {'_id': ObjectId(file_id), **ACTIVE_FILE},
        {'size': 1, 'mime_type': 1, 'telegram_id': 1, 'telegram_parts': 1},
    )
    if not file:
        return 'File not found', 404

    size = file.get('size', 0)
    mime_type = file.get('mime_type') or 'application/octet-stream'
    attachment = mime_type not in SAFE_MEDIA_TYPES
    if attachment:
        mime_type = 'application/octet-stream'
    etag = f'{file["_id"]}-{size}'
    response = Response(content_type=mime_type)
    response.headers['Content-Security-Policy'] = "default-src 'none'; sandbox"
    if attachment:
        response.headers['Content-Disposition'] = 'attachment'
    response.set_etag(etag)
    response.cache_control.private = True
    response.cache_control.max_age = MEDIA_MAX_AGE
    response.headers['Accept-Ranges'] = 'bytes'

    if request.if_none_match.star_tag or request.if_none_match.contains_weak(etag):
        response.status_code = 304
        return response

    start, stop = 0, size
    if_range = request.headers.get('If-Range')
    may_use_range = not if_range or if_range == response.headers['ETag']
    if request.headers.get('Range') and may_use_range:
        requested = request.range
        interval = requested.range_for_length(size) if requested else None
        if interval is None:
            return Response(status=416, headers={'Content-Range': f'bytes */{size}'})
        start, stop = interval
        stop = min(stop, start + MAX_RANGE_SIZE)
        response.status_code = 206
        response.headers['Content-Range'] = f'bytes {start}-{stop - 1}/{size}'

    response.content_length = stop - start
    if request.method == 'HEAD' or start == stop:
        return response

    stream = iter_file_bytes(file, start, stop)
    try:
        first = next(stream)
    except MediaUnavailable:
        return 'File temporarily unavailable', 502
    response.response = chain((first,), stream)
    response.call_on_close(stream.close)
    return response


def _view_back_destination(user):
    if not user:
        return url_for('files.index'), 'Back to MediaNest'
    dashboard_path = url_for('files.dashboard')
    admin_path = url_for('files.admin_panel')
    if request.referrer:
        ref = urlsplit(request.referrer)
        if ref.netloc == request.host:
            target = f'{ref.path}?{ref.query}' if ref.query else ref.path
            if ref.path == admin_path and user.get('role') == 'admin':
                return target, 'Back to Admin'
            if ref.path == dashboard_path:
                return target, 'Back to dashboard'
    return dashboard_path, 'Back to dashboard'


@files_bp.route('/view/<file_id>')
def view_file_route(file_id):
    if not ObjectId.is_valid(file_id):
        return "File not found", 404
    file = get_db().files.find_one({'_id': ObjectId(file_id), **ACTIVE_FILE}, {THUMBNAIL_FIELD: 0, 'telegram_parts': 0})
    if not file:
        return "File not found", 404
        
    proxy_link = url_for('files.proxy_file', file_id=file_id, _external=True)
    back_url, back_label = _view_back_destination(get_user())

    return render_template('view.html', file=file, direct_link=proxy_link, back_url=back_url, back_label=back_label)


@files_bp.route('/view/<file_id>/inc', methods=['POST'])
def increment_views(file_id):
    if not ObjectId.is_valid(file_id):
        return jsonify({'success': False}), 404
    result = get_db().files.update_one({'_id': ObjectId(file_id), **ACTIVE_FILE}, {'$inc': {'views': 1}})
    return jsonify({'success': bool(result.matched_count)}), 200 if result.matched_count else 404


@files_bp.route('/like/<file_id>', methods=['POST'])
def like_file(file_id):
    if not ObjectId.is_valid(file_id):
        return jsonify({'error': 'File not found'}), 404
    file = get_db().files.find_one_and_update(
        {'_id': ObjectId(file_id), **ACTIVE_FILE},
        {'$inc': {'likes': 1}},
        projection={'likes': 1},
        return_document=True,
    )
    if not file:
        return jsonify({'error': 'File not found'}), 404
    return jsonify({'success': True, 'likes': file['likes']})

@files_bp.route('/admin')
def admin_panel():
    user = get_user()
    if not user or user.get('role') != 'admin':
        return redirect(url_for('files.dashboard'))
        
    storage, count = file_usage(get_db().files, {})
    stats = {
        'users': get_db().users.count_documents({}),
        'files': count,
        'storage': storage,
    }
    
    recent_files = list(get_db().files.find(
        ACTIVE_FILE, {'filename': 1, 'size': 1, 'upload_date': 1, 'user_id': 1},
    ).sort('upload_date', -1).limit(50))
    
    for f in recent_files:
        if f.get('user_id'):
            u = get_db().users.find_one({'_id': f['user_id']}, {'name': 1})
            f['user_name'] = u['name'] if u else 'Unknown'
        else:
            f['user_name'] = 'Anonymous'
            
    return render_template('admin.html', stats=stats, recent_files=recent_files)
