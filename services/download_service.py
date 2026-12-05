from contextlib import closing
from os.path import splitext
from zipfile import ZipFile, ZipInfo

from werkzeug.utils import secure_filename

from services.media_service import iter_file_bytes


class ZipBuffer:
    """Keep only the bytes queued for the next chunk of a non-seekable ZIP."""

    def __init__(self):
        self.pending = bytearray()

    def write(self, data):
        self.pending.extend(data)
        return len(data)

    def flush(self):
        pass

    def drain(self):
        data = bytes(self.pending)
        self.pending.clear()
        return data


def stream_file_zip(files):
    buffer = ZipBuffer()
    used_names = set()
    # Images, audio and video are already compressed. Store their original bytes.
    with ZipFile(buffer, mode='w') as archive:
        for file in files:
            safe_name = secure_filename(file.get('filename') or '') or 'file'
            stem, extension = splitext(safe_name)
            stem, extension = stem[:180], extension[:32]
            name = stem + extension
            sequence = 2
            while name.casefold() in used_names:
                name = f'{stem} ({sequence}){extension}'
                sequence += 1
            used_names.add(name.casefold())

            size = file['size']
            member = ZipInfo(name)
            member.file_size = size
            with archive.open(member, 'w') as entry:
                if size:
                    with closing(iter_file_bytes(file, 0, size)) as chunks:
                        for chunk in chunks:
                            entry.write(chunk)
                            yield buffer.drain()
            yield buffer.drain()
    yield buffer.drain()
