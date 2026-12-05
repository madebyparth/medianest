from collections import OrderedDict
from threading import Lock
from time import monotonic

from requests import RequestException
from werkzeug.http import parse_content_range_header

from utils.storage import TelegramStorage


# Uploaded parts use fixed 19 MiB boundaries.
PART_SIZE = 19 * 1024 * 1024
LINK_TTL = 3000
LINK_CACHE_LIMIT = 1024
link_cache = OrderedDict()
link_cache_lock = Lock()


class MediaUnavailable(Exception):
    pass


def part_link(storage, file_id):
    with link_cache_lock:
        cached = link_cache.get(file_id)
        if cached and cached[1] > monotonic():
            link_cache.move_to_end(file_id)
            return cached[0]

    link = storage.get_file_link(file_id)
    if not link or link == '#':
        raise MediaUnavailable('Media source could not be resolved.')

    with link_cache_lock:
        link_cache[file_id] = (link, monotonic() + LINK_TTL)
        link_cache.move_to_end(file_id)
        if len(link_cache) > LINK_CACHE_LIMIT:
            link_cache.popitem(last=False)
    return link


def iter_file_bytes(file, start, stop):
    """Stream the requested half-open byte interval across stored parts."""
    parts = file.get('telegram_parts') or [{'file_id': file.get('telegram_id')}]
    part_size = file['size'] if len(parts) == 1 else PART_SIZE
    storage = TelegramStorage()
    with storage.session as client:
        while start < stop:
            index, offset = divmod(start, part_size)
            if index >= len(parts) or not parts[index].get('file_id'):
                raise MediaUnavailable('Media part is missing.')
            expected = min(stop - start, part_size - offset)
            link = part_link(storage, parts[index]['file_id'])
            try:
                with client.get(
                    link, stream=True, timeout=(4, 20),
                    headers={'Range': f'bytes={offset}-{offset + expected - 1}', 'Accept-Encoding': 'identity'},
                ) as response:
                    content_range = parse_content_range_header(response.headers.get('Content-Range'))
                    usable = (
                        response.status_code == 206 and content_range and content_range.start == offset
                    ) or response.status_code == 200
                    if not usable:
                        raise MediaUnavailable('Media source returned an invalid response.')
                    skip = offset if response.status_code == 200 else 0
                    remaining = expected
                    for block in response.iter_content(chunk_size=64 * 1024):
                        if skip:
                            skipped = min(skip, len(block))
                            block = block[skipped:]
                            skip -= skipped
                        if block:
                            data = block[:remaining]
                            remaining -= len(data)
                            yield data
                            if not remaining:
                                break
                    if remaining:
                        raise MediaUnavailable('Media response ended early.')
            except RequestException as error:
                raise MediaUnavailable('Media source did not respond.') from error
            start += expected
