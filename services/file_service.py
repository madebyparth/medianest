import os
import time
import math
import threading
from datetime import datetime
from werkzeug.utils import secure_filename
import filetype

from extensions import get_db
from config import PLANS
from utils.helpers import format_size

# --- Upload Status Tracking (thread-safe) ---

UPLOAD_STATUSES = {}
UPLOAD_STATUSES_LOCK = threading.Lock()


def clean_old_statuses():
    now = time.time()
    with UPLOAD_STATUSES_LOCK:
        for tid in list(UPLOAD_STATUSES.keys()):
            if now - UPLOAD_STATUSES[tid].get('timestamp', 0) > 600:
                UPLOAD_STATUSES.pop(tid, None)


# --- Shared Deletion Logic ---

def delete_file_from_storage(file_doc):
    """Delete a file's Telegram messages. Used by both web and API delete routes."""
    from utils.storage import TelegramStorage
    storage = TelegramStorage()

    parts = file_doc.get('telegram_parts', [])
    if parts:
        print(f"🗑️ Deleting {len(parts)} chunks for: {file_doc.get('_id')}")
        for part in parts:
            msg_id = part.get('message_id')
            if msg_id:
                try:
                    storage.delete_message(msg_id)
                except Exception as e:
                    print(f"Failed to delete msg {msg_id}: {e}")
    else:
        # Legacy/Fallback
        tg_msg_id = file_doc.get('telegram_message_id')
        if tg_msg_id:
            try:
                storage.delete_message(tg_msg_id)
            except Exception as e:
                print(f"❌ Failed to delete from Telegram: {e}")


# --- Core Upload Logic ---

def process_upload_core(file, user, task_id=None):
    if file.filename == '':
        return {'error': 'No selected file'}, 400
        
    filename = secure_filename(file.filename)
    if not filename:
        return {'error': 'Invalid filename'}, 400
        
    # MIME Spoofing Check
    header = file.read(2048)
    file.seek(0)
    kind = filetype.guess(header)
    if not kind or not kind.mime.startswith(('image/', 'video/', 'audio/')):
        return {'error': 'Invalid or unsafe file format detected. Only true images, videos, and audio files are allowed.'}, 400
        
    if user:
        plan_name = user.get('plan', 'free_reg')
    else:
        plan_name = 'free_no_reg'
        
    plan = PLANS[plan_name]
    
    file.seek(0, os.SEEK_END)
    file_size = file.tell()
    file.seek(0)
    
    if file_size > plan['max_file_size']:
        return {'error': f'File too large. Limit is {format_size(plan["max_file_size"])}'}, 400
        
    if user:
        current_usage = user.get('used_storage', 0)
        if plan.get('total_storage') and plan['total_storage'] != float('inf') and (current_usage + file_size > plan['total_storage']):
             return {'error': 'Storage limit exceeded. Upgrade to Premium.'}, 400
        
        today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        daily_count = get_db().files.count_documents({
            'user_id': user['_id'],
            'upload_date': {'$gte': today_start}
        })
        
        if daily_count >= plan['max_daily_uploads']:
            return {'error': f'Daily upload limit reached ({plan["max_daily_uploads"]} files/day). Upgrade to Premium.'}, 400

    clean_old_statuses()
    
    if task_id:
        with UPLOAD_STATUSES_LOCK:
            UPLOAD_STATUSES[task_id] = {
                'status': 'uploading_to_telegram',
                'percent': 0,
                'progress_text': '0%',
                'speed': '0 B/s',
                'eta': 'Estimating...',
                'transferred': f"0 B / {format_size(file_size)}",
                'part_info': '',
                'timestamp': time.time()
            }

        start_time = time.time()
        
        def progress_cb(uploaded_bytes, total_bytes, part_num, total_parts, status):
            elapsed = time.time() - start_time
            percent = int((uploaded_bytes / total_bytes) * 100) if total_bytes > 0 else 0
            percent = min(percent, 100)
            
            progress_text = f"{percent}%"
            
            speed_val = uploaded_bytes / elapsed if elapsed > 0 else 0
            if speed_val >= 1024 * 1024:
                speed_str = f"{speed_val / (1024 * 1024):.1f} MB/s"
            elif speed_val >= 1024:
                speed_str = f"{speed_val / 1024:.0f} KB/s"
            else:
                speed_str = f"{speed_val:.0f} B/s"
                
            eta_str = "Estimating..."
            if speed_val > 0:
                rem = total_bytes - uploaded_bytes
                rem_sec = rem / speed_val
                if rem_sec < 1:
                    eta_str = "ETA: < 1s"
                elif rem_sec < 60:
                    eta_str = f"ETA: {math.ceil(rem_sec)}s"
                else:
                    eta_str = f"ETA: {int(rem_sec // 60)}m {int(math.ceil(rem_sec % 60))}s"
                    
            def fmt_b(b):
                if b == 0: return "0 B"
                for u in ['B', 'KB', 'MB', 'GB']:
                    if b < 1024:
                        return f"{b:.2f} {u}" if u != 'B' else f"{b} {u}"
                    b /= 1024
                return f"{b:.1f} GB"
                
            with UPLOAD_STATUSES_LOCK:
                if task_id in UPLOAD_STATUSES:
                    UPLOAD_STATUSES[task_id].update({
                        'status': 'uploading_to_telegram',
                        'percent': percent,
                        'progress_text': progress_text,
                        'speed': speed_str,
                        'eta': eta_str,
                        'transferred': f"{fmt_b(uploaded_bytes)} / {fmt_b(total_bytes)}",
                        'part_info': f"Part {part_num} of {total_parts}" if total_parts > 1 else "",
                        'timestamp': time.time()
                    })
    else:
        progress_cb = None

    try:
        from utils.storage import TelegramStorage
        storage = TelegramStorage()
        upload_result = storage.upload_file(file, progress_callback=progress_cb)
        
        telegram_parts = []
        
        if isinstance(upload_result, dict) and 'parts' in upload_result:
            parts_data = upload_result['parts']
            telegram_file_id = parts_data[0]['file_id']
            telegram_message_id = parts_data[0]['message_id']
            telegram_parts = parts_data
        elif isinstance(upload_result, dict):
            telegram_file_id = upload_result.get('file_id')
            telegram_message_id = upload_result.get('message_id')
            telegram_parts = [upload_result]
        else:
            telegram_file_id = upload_result
            telegram_message_id = None
            telegram_parts = [{'file_id': upload_result, 'message_id': None}]
            
    except Exception as e:
        if task_id:
            with UPLOAD_STATUSES_LOCK:
                UPLOAD_STATUSES[task_id] = {
                    'status': 'failed',
                    'error': str(e),
                    'timestamp': time.time()
                }
        return {'error': f'Failed to upload to storage: {str(e)}'}, 500
    
    file_doc = {
        'filename': filename,
        'size': file_size,
        'upload_date': datetime.utcnow(),
        'telegram_id': telegram_file_id,
        'telegram_message_id': telegram_message_id,
        'telegram_parts': telegram_parts,
        'mime_type': kind.mime if kind else file.content_type,
        'views': 0,
        'likes': 0
    }
    
    if user:
        file_doc['user_id'] = user['_id']
    else:
        file_doc['user_id'] = None
    
    result = get_db().files.insert_one(file_doc)
    file_id = result.inserted_id
    
    if user:
        get_db().users.update_one({'_id': user['_id']}, {'$inc': {'used_storage': file_size}})
    
    if task_id:
        with UPLOAD_STATUSES_LOCK:
            UPLOAD_STATUSES[task_id] = {
                'status': 'completed',
                'file_id': str(file_id),
                'timestamp': time.time()
            }
            
    return {'success': True, 'message': 'File uploaded successfully', 'file_id': str(file_id)}, 200
