from datetime import datetime, timedelta, timezone
from threading import Lock, Thread
from time import sleep
from uuid import uuid4

from pymongo import ReturnDocument

from extensions import get_db
from utils.storage import StorageDeleteError, TelegramStorage


ACTIVE_FILE = {'deletion': {'$exists': False}}
CLEANUP_LEASE = timedelta(minutes=1)


def queue_file_deletions(collection, scope):
    return collection.update_many(
        {**scope, **ACTIVE_FILE},
        {'$set': {'deletion': {'next_at': datetime.now(timezone.utc), 'cursor': 0}}},
    )


def clean_one_part(collection, logger):
    now = datetime.now(timezone.utc)
    token = uuid4().hex
    job = collection.find_one_and_update(
        {'deletion.next_at': {'$lte': now}},
        {'$set': {'deletion.next_at': now + CLEANUP_LEASE, 'deletion.token': token}},
        projection={'deletion': 1, 'telegram_parts': 1, 'telegram_message_id': 1},
        sort=[('deletion.next_at', 1)],
        return_document=ReturnDocument.AFTER,
    )
    if not job:
        return 5

    scope = {'_id': job['_id'], 'deletion.token': token}
    state = job['deletion']
    parts = job.get('telegram_parts') or []
    messages = list(dict.fromkeys(part['message_id'] for part in parts if part.get('message_id')))
    if not messages and job.get('telegram_message_id'):
        messages = [job['telegram_message_id']]
    cursor = state['cursor']
    failed = state.get('failed', 0)

    if cursor < len(messages):
        try:
            storage = TelegramStorage()
            with storage.session:
                storage.delete_message(messages[cursor])
        except StorageDeleteError as error:
            if not error.permanent:
                attempts = state.get('attempts', 0) + 1
                delay = max(error.retry_after, min(900, 2 ** min(attempts, 10)))
                collection.update_one(scope, {'$set': {
                    'deletion.attempts': attempts,
                    'deletion.next_at': datetime.now(timezone.utc) + timedelta(seconds=delay),
                }})
                return max(1, error.retry_after)
            failed += 1
        cursor += 1

    if cursor < len(messages):
        collection.update_one(scope, {'$set': {
            'deletion.cursor': cursor,
            'deletion.failed': failed,
            'deletion.attempts': 0,
            'deletion.next_at': datetime.now(timezone.utc) + timedelta(seconds=1),
        }})
    elif failed:
        collection.update_one(scope, {
            '$set': {'deletion.cursor': cursor, 'deletion.failed': failed},
            '$unset': {'deletion.next_at': '', 'deletion.token': ''},
        })
        logger.warning('Storage refused to remove %s part(s) of file %s', failed, job['_id'])
    else:
        collection.delete_one(scope)
    return 1


def install_deletion_worker(app):
    lock = Lock()
    worker = None

    def run():
        with app.app_context():
            collection = get_db().files
            indexed = False
            while True:
                try:
                    if not indexed:
                        collection.create_index('deletion.next_at', sparse=True)
                        indexed = True
                    delay = clean_one_part(collection, app.logger)
                except Exception:
                    app.logger.exception('Background file cleanup will retry.')
                    delay = 10
                sleep(delay)

    @app.before_request
    def ensure_deletion_worker():
        nonlocal worker
        if app.testing or (worker and worker.is_alive()):
            return
        with lock:
            if not worker or not worker.is_alive():
                worker = Thread(target=run, name='file-cleanup', daemon=True)
                worker.start()
