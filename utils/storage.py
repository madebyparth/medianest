import requests
import os
import time

class ProgressReader:
    def __init__(self, data, callback):
        if isinstance(data, bytes):
            import io
            self._file = io.BytesIO(data)
            self._len = len(data)
        else:
            self._file = data
            try:
                curr = data.tell()
                data.seek(0, 2)
                self._len = data.tell()
                data.seek(curr)
            except:
                self._len = 0
        self._callback = callback
        self._read_bytes = 0

    def read(self, size=-1):
        chunk = self._file.read(size)
        if chunk:
            self._read_bytes += len(chunk)
            if self._callback:
                try:
                    self._callback(self._read_bytes, self._len)
                except:
                    pass
        return chunk

    def seek(self, offset, whence=0):
        if hasattr(self._file, 'seek'):
            res = self._file.seek(offset, whence)
            if offset == 0 and whence == 0:
                self._read_bytes = 0
            return res
        raise OSError("Seek not supported")

    def tell(self):
        if hasattr(self._file, 'tell'):
            return self._file.tell()
        return self._read_bytes

    def __len__(self):
        return self._len


TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")


class StorageDeleteError(Exception):
    def __init__(self, *, retry_after=0, permanent=False):
        super().__init__('Storage rejected the deletion.')
        self.retry_after = retry_after
        self.permanent = permanent


class TelegramStorage:
    def __init__(self, token=None, chat_id=None):
        self.token = token or TELEGRAM_BOT_TOKEN
        self.chat_id = chat_id or TELEGRAM_CHAT_ID
        self.base_url = f"https://api.telegram.org/bot{self.token}"
        self.session = requests.Session()

    def upload_file(self, file_storage, progress_callback=None):
        """
        Uploads a file to Telegram, splitting into chunks if > 19MB.
        Uses parallel uploads (max 4 workers) for speed.
        Streams chunks dynamically to avoid memory exhaustion.
        """
        CHUNK_SIZE = 19 * 1024 * 1024
        
        if not self.token or not self.chat_id:
             if progress_callback:
                 progress_callback(0, 0, 1, 1, 'done')
             return {'parts': [{'file_id': "mock_file_id_123", 'message_id': 1}]}
             
        file_storage.seek(0, os.SEEK_END)
        file_size = file_storage.tell()
        file_storage.seek(0)
        
        parts = []
        
        if file_size <= CHUNK_SIZE:
             if progress_callback:
                 progress_callback(0, file_size, 1, 1, 'uploading')
             
             res = self._upload_single(
                 file_storage.filename, file_storage, file_storage.content_type,
                 progress_callback=lambda sent, total: progress_callback(sent, file_size, 1, 1, 'uploading') if progress_callback else None
             )
             parts.append(res)
             
             if progress_callback:
                 progress_callback(file_size, file_size, 1, 1, 'done')
        else:
             from concurrent.futures import ThreadPoolExecutor, as_completed, FIRST_COMPLETED, wait
             import threading
             import math
             
             print(f"Starting Parallel Upload for {file_storage.filename} ({file_size / (1024*1024):.2f} MB)")
             
             total_parts = math.ceil(file_size / CHUNK_SIZE)
             
             lock = threading.Lock()
             part_progress = {}
             
             def make_part_callback(p_num):
                 def cb(sent, total):
                     if progress_callback:
                         with lock:
                             part_progress[p_num] = sent
                             total_uploaded = sum(part_progress.values())
                             progress_callback(total_uploaded, file_size, p_num, total_parts, 'uploading')
                 return cb
             
             if progress_callback:
                 progress_callback(0, file_size, 0, total_parts, 'uploading')
             
             with ThreadPoolExecutor(max_workers=4) as executor:
                  active_futures = set()
                  results = {}
                  
                  part_num = 1
                  while True:
                      if len(active_futures) >= 4:
                          done, active_futures = wait(active_futures, return_when=FIRST_COMPLETED)
                          for future in done:
                              p_num, res = future.result()
                              results[p_num] = res
                      
                      chunk_data = file_storage.read(CHUNK_SIZE)
                      if not chunk_data:
                          break
                          
                      part_progress[part_num] = 0
                      part_name = f"{file_storage.filename}.part{part_num}"
                      
                      def worker(p_num, c_data, p_name):
                          res = self._upload_single(
                              p_name, c_data, file_storage.content_type, 
                              progress_callback=make_part_callback(p_num)
                          )
                          return p_num, res

                      future = executor.submit(worker, part_num, chunk_data, part_name)
                      active_futures.add(future)
                      part_num += 1
                  
                  for future in as_completed(active_futures):
                       p_num, res = future.result()
                       results[p_num] = res
            
                  for i in range(1, total_parts + 1):
                       if i in results:
                           parts.append(results[i])
                       else:
                           raise Exception(f"Missing part {i}")
             
             if progress_callback:
                 progress_callback(file_size, file_size, total_parts, total_parts, 'done')
                  
        return {'parts': parts}

    def _upload_single(self, filename, file_data, content_type, progress_callback=None):

        url = f"{self.base_url}/sendDocument"
        max_retries = 3
        
        for attempt in range(max_retries):
            try:
                if hasattr(file_data, 'seek'):
                    file_data.seek(0)
                    
                if progress_callback:
                    from requests_toolbelt.multipart.encoder import MultipartEncoder, MultipartEncoderMonitor
                    
                    encoder = MultipartEncoder(
                        fields={
                            'chat_id': str(self.chat_id),
                            'document': (filename, file_data, content_type)
                        }
                    )
                    
                    def monitor_cb(monitor):
                        try:
                            progress_callback(monitor.bytes_read, monitor.len)
                        except Exception:
                            pass
                    
                    monitor = MultipartEncoderMonitor(encoder, monitor_cb)
                    headers = {'Content-Type': monitor.content_type}
                    
                    response = self.session.post(url, data=monitor, headers=headers, timeout=(4, 90))
                else:
                    files = {'document': (filename, file_data, content_type)}
                    data = {'chat_id': str(self.chat_id)}
                    response = self.session.post(url, data=data, files=files, timeout=(4, 90))
                
                response.raise_for_status()
                result = response.json()
                
                if result.get('ok'):
                    msg = result['result']
                    file_id = None
                    if 'document' in msg:
                        file_id = msg['document']['file_id']
                    elif 'video' in msg:
                        file_id = msg['video']['file_id']
                    elif 'audio' in msg:
                        file_id = msg['audio']['file_id']
                    elif 'photo' in msg:
                         file_id = msg['photo'][-1]['file_id']
                    else:
                         for key in ['voice', 'video_note', 'sticker', 'animation']:
                                if key in msg:
                                    file_id = msg[key]['file_id']
                                    break
                    
                    if not file_id:
                         raise Exception(f"No file_id in response: {msg.keys()}")
                         
                    return {'file_id': file_id, 'message_id': msg.get('message_id')}
                else:
                    raise Exception(f"Telegram API Error: {result.get('description')}")
                    
            except Exception:
                if attempt == max_retries - 1:
                    raise RuntimeError('The storage provider rejected the upload.') from None
                time.sleep(2 ** attempt)

    def get_file_link(self, file_id):
        if not self.token:
             return "#"
             
        url = f"{self.base_url}/getFile"
        params = {'file_id': file_id}
        
        try:
            response = self.session.get(url, params=params, timeout=(4, 10))
            response.raise_for_status()
            result = response.json()
            
            if result.get('ok'):
                file_path = result['result']['file_path']
                return f"https://api.telegram.org/file/bot{self.token}/{file_path}"
            else:
                return None
        except Exception:
            return None

    def delete_message(self, message_id):
        if not self.token or not self.chat_id:
            raise StorageDeleteError()
        try:
            response = self.session.post(
                f'{self.base_url}/deleteMessage',
                data={'chat_id': self.chat_id, 'message_id': message_id},
                timeout=(4, 10),
            )
            result = response.json()
        except (requests.RequestException, ValueError):
            raise StorageDeleteError() from None
        if result.get('ok'):
            return
        description = result.get('description', '').lower()
        if response.status_code == 400 and 'message to delete not found' in description:
            return
        retry_after = (result.get('parameters') or {}).get('retry_after', 0)
        raise StorageDeleteError(
            retry_after=retry_after if isinstance(retry_after, int) else 0,
            permanent=response.status_code == 400 and (
                "message can't be deleted" in description or 'message can not be deleted' in description
            ),
        )
