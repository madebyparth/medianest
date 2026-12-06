from datetime import datetime, timedelta, timezone
import hmac
from time import time

from flask import current_app
from pymongo import ReturnDocument

from extensions import get_db


def allow_requests(category, subject, maximum, window):
    start = int(time()) // window * window
    digest = hmac.digest(
        current_app.secret_key.encode(), f'{category}:{subject}'.encode(), 'sha256',
    ).hex()
    record = get_db().request_limits.find_one_and_update(
        {'_id': f'{digest}:{start}'},
        {
            '$inc': {'count': 1},
            '$setOnInsert': {
                'expires_at': datetime.fromtimestamp(start, timezone.utc) + timedelta(seconds=window),
            },
        },
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return record['count'] <= maximum
