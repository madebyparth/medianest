# MediaNest

A media hosting platform that uses **Telegram as its file storage backend**. Files are uploaded through a Flask web interface, split into 19 MB chunks when necessary, stored as Telegram bot messages, and served back through a streaming proxy with HTTP Range request support. MongoDB tracks file metadata and user accounts.

---

![MediaNest Landing Page](assets/screenshots/landing.png)

---

## Why MediaNest?

Most file hosting projects reach for S3, Cloudflare R2, or similar object storage. MediaNest takes a different approach: it uses the **Telegram Bot API** as a zero-cost storage layer.

Files sent to a private Telegram channel via a bot are persistently available through Telegram's CDN. MediaNest sits in front of that, handling uploads, access control, metadata, and streaming delivery.

The tradeoffs are real and worth understanding:

- Upload and download speed is constrained by Telegram's rate limits and CDN performance
- Files larger than 19 MB must be split into chunks, with each chunk uploaded as a separate message
- All download traffic is proxied through your server — there is no direct CDN delivery to the end user
- Telegram's 2 GB file size limit per part applies to premium-plan uploads

This is an engineering experiment, not a production replacement for dedicated object storage. The interesting part is that it works — including progress tracking, parallel chunk uploads, range-request streaming, and a REST API — all backed by Telegram.

---

## Features

### Storage & Upload
- **Telegram-backed storage** — files stored as bot messages in a private channel
- **Automatic file chunking** — files > 19 MB are split into 19 MB parts and stored as separate messages
- **Parallel chunk uploads** — up to 4 chunks are uploaded concurrently using `ThreadPoolExecutor`
- **Upload progress tracking** — real-time percent, speed (B/s → MB/s), ETA, and per-part info via a polling endpoint
- **Retry logic** — each chunk upload retries up to 3 times with exponential backoff
- **MIME magic-byte validation** — the first 2048 bytes of every file are inspected with `filetype` to block spoofed extensions
- **Anonymous uploads** — unauthenticated users can upload files (with stricter limits); files are claimed on login

### Download & Streaming
- **Range request support** — the proxy endpoint handles `Range:` headers for video/audio seek
- **Chunk-aware range routing** — byte ranges are mapped to the correct Telegram message part
- **Telegram link caching** — resolved Telegram CDN URLs are cached for 50 minutes to avoid repeated `getFile` API calls
- **Streaming response** — content is streamed with `stream_with_context` and `iter_content`, not buffered in memory
- **50 MB response cap** — individual range responses are capped to prevent abuse

### Accounts & Access
- **Phone OTP authentication** — via [Phone.Email](https://phone.email) API
- **Anonymous file claiming** — files uploaded before login are attached to the account on OTP verification
- **Three plan tiers** — `free_no_reg` (5 MB, 50/day), `free_reg` (50 MB, 100/day), `premium` (2 GB, unlimited)
- **Premium subscription** — monthly billing via Razorpay with intro pricing and automatic expiry checks

### REST API
- **API key authentication** — per-user key, regeneratable from the dashboard
- **Public API v1** — upload, list, get metadata, delete, and account info endpoints
- **CSRF-exempt API routes** — all `/api/v1/*` endpoints explicitly exempt from CSRF

### Developer Experience
- **Developer dashboard** — shows your API key and live curl examples
- **Persistent `requests.Session`** — `TelegramStorage` reuses a single HTTP session across all Telegram calls
- **Per-request upload status** — `task_id` query param lets the frontend poll `/upload-status/<task_id>` during background uploads

### Management
- **File dashboard** — paginated file manager (15 per page) with storage usage display
- **Views and likes** — per-file view counter (incremented client-side to prevent spam) and like counter
- **Admin panel** — site-wide stats and recent file list, restricted to `role: admin` users
- **File deletion** — removes the Telegram messages and decrements the user's storage counter

---

## Screenshots

| Landing | Login | Pricing |
|---|---|---|
| ![Landing](assets/screenshots/landing.png) | ![Login](assets/screenshots/login.png) | ![Billing](assets/screenshots/billing.png) |

---

## How It Works

### Architecture

```mermaid
flowchart TD
    Browser["Browser / API Client"]
    Flask["Flask (routes/)"]
    FileService["File Service\n(services/file_service.py)"]
    Mongo[("MongoDB\nfiles · users")]
    TelegramStorage["TelegramStorage\n(utils/storage.py)"]
    TelegramAPI["Telegram Bot API"]

    Browser -->|"POST /upload\nPOST /api/v1/upload"| Flask
    Flask --> FileService
    FileService -->|"Insert file metadata"| Mongo
    FileService --> TelegramStorage
    TelegramStorage -->|"sendDocument"| TelegramAPI

    Browser -->|"GET /proxy/<id>"| Flask
    Flask -->|"Lookup metadata"| Mongo
    Flask -->|"getFile → CDN URL"| TelegramAPI
    Flask -->|"Stream Range response"| Browser
```

### Upload Flow

1. The client posts a file to `/upload` (web) or `/api/v1/upload` (API), optionally with a `task_id` query parameter for progress polling.
2. `process_upload_core()` in `file_service.py`:
   - Sanitizes the filename with `secure_filename`
   - Reads the first 2048 bytes and calls `filetype.guess()` to validate the real MIME type
   - Checks plan limits (file size, daily upload count, storage quota)
   - Initializes the upload status entry in a thread-safe dict
3. `TelegramStorage.upload_file()`:
   - If the file is ≤ 19 MB: uploads directly via `sendDocument`
   - If the file is > 19 MB: reads in 19 MB chunks, submits each chunk to a `ThreadPoolExecutor` (max 4 workers), collects results in order
   - Each upload uses `MultipartEncoderMonitor` from `requests-toolbelt` to stream bytes and fire the progress callback
   - Failed chunks retry up to 3 times with `2^attempt` second delays
4. The returned `file_id` and `message_id` for each part are stored in MongoDB (`telegram_parts` array).
5. The user's `used_storage` field is incremented atomically.

### Download / Streaming Flow

1. Client requests `GET /proxy/<file_id>` with an optional `Range: bytes=X-Y` header.
2. The route reads the file's `telegram_parts` from MongoDB to determine which 19 MB chunk the requested byte range falls in.
3. It calls `TelegramStorage.get_file_link()` to resolve the Telegram CDN URL for that specific chunk's `file_id`. The resolved URL is cached for 50 minutes.
4. A `Range: bytes=local_start-` request is forwarded to Telegram's CDN.
5. The response is streamed back to the client as an HTTP 206 response using `stream_with_context`, with correct `Content-Range` and `Content-Length` headers.

This means browsers and video players can seek freely — each seek triggers a new range request, which is resolved to the correct chunk transparently.

---

## Project Structure

```
MediaNest/
├── app.py              # App factory: create_app(), Blueprint registration
├── config.py           # Environment variables and plan definitions
├── extensions.py       # Shared Flask extensions (PyMongo, CSRFProtect, get_db, get_user)
│
├── routes/
│   ├── auth.py         # /login, /verify-otp, /resend-otp, /login-existing, /logout
│   ├── files.py        # /, /dashboard, /upload, /proxy, /view, /delete, /admin
│   ├── api.py          # /api/v1/* endpoints, api_key_required decorator, /developers
│   └── billing.py      # /billing, /api/create-order, /api/verify-payment
│
├── services/
│   └── file_service.py # process_upload_core(), delete_file_from_storage(), upload status tracking
│
├── utils/
│   ├── storage.py      # TelegramStorage class, ProgressReader, chunk upload logic
│   └── helpers.py      # format_size(), allowed_file()
│
├── templates/          # Jinja2 HTML templates (Tailwind CSS, GSAP)
├── assets/
│   └── screenshots/
└── .env                # Local secrets (not committed)
```

---

## REST API

All API endpoints require an `x-api-key` header. Obtain your key from the `/developers` page after logging in.

```
x-api-key: YOUR_API_KEY
```

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/api/v1/upload` | Upload a file |
| `GET` | `/api/v1/list` | List your files (`limit`, `skip` params) |
| `GET` | `/api/v1/files/<id>` | Get file metadata |
| `DELETE` | `/api/v1/delete/<id>` | Delete a file |
| `GET` | `/api/v1/me` | Account info, plan, and storage usage |

### Examples

```bash
# Upload a file
curl -X POST https://your-instance.com/api/v1/upload \
  -H "x-api-key: YOUR_API_KEY" \
  -F "file=@video.mp4"

# List files
curl https://your-instance.com/api/v1/list?limit=10 \
  -H "x-api-key: YOUR_API_KEY"

# Delete a file
curl -X DELETE https://your-instance.com/api/v1/delete/FILE_ID \
  -H "x-api-key: YOUR_API_KEY"
```

**Upload response:**
```json
{
  "success": true,
  "file": {
    "id": "64f3a...",
    "name": "video.mp4",
    "url": "https://your-instance.com/view/64f3a...",
    "download_url": "https://your-instance.com/proxy/64f3a..."
  }
}
```

---

## Installation

### Prerequisites

- Python 3.10+
- MongoDB (local or Atlas)
- A Telegram bot and a private channel/group ([create a bot via @BotFather](https://t.me/botfather))
- Razorpay account (required only if you want billing functionality)
- Phone.Email account (for OTP authentication)

### Steps

```bash
# 1. Clone the repository
git clone https://github.com/your-username/medianest.git
cd medianest

# 2. Create and activate a virtual environment
python -m venv venv
# Windows
venv\Scripts\activate
# macOS/Linux
source venv/bin/activate

# 3. Install dependencies
pip install flask flask-pymongo flask-wtf werkzeug filetype requests \
            requests-toolbelt razorpay python-dotenv

# 4. Configure environment variables
cp .env.example .env
# Edit .env with your credentials

# 5. Start the development server
python app.py
```

The app will be available at `http://localhost:5000`.

### Environment Variables

Copy `.env.example` to `.env` and fill in your values:

```env
SECRET_KEY=
MONGO_URI=
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
RAZORPAY_KEY=
RAZORPAY_SECRET=
PHONE_EMAIL_CLIENT_ID=
```

| Variable | Description |
|---|---|
| `SECRET_KEY` | Flask session signing key. Use a long random string. |
| `MONGO_URI` | MongoDB connection string (e.g. `mongodb://localhost:27017/`) |
| `TELEGRAM_BOT_TOKEN` | Token from @BotFather |
| `TELEGRAM_CHAT_ID` | ID of the private channel/group where files will be stored. The bot must be an admin. |
| `RAZORPAY_KEY` | Razorpay publishable key (optional, for billing) |
| `RAZORPAY_SECRET` | Razorpay secret key (optional, for billing) |
| `PHONE_EMAIL_CLIENT_ID` | Client ID from phone.email (for OTP login) |

---

## Security

The following measures are implemented:

- **Password hashing** — `werkzeug.security.generate_password_hash` / `check_password_hash`
- **CSRF protection** — `flask-wtf` CSRFProtect on all form-based routes; API routes explicitly exempted with `@csrf.exempt`
- **MIME magic-byte validation** — the actual file bytes are inspected with `filetype.guess()`, not just the extension or `Content-Type` header
- **`secure_filename`** — applied to all uploaded filenames before storage
- **File ownership checks** — delete routes verify the requesting user owns the file (or has `role: admin`)
- **API key authentication** — `api_key_required` decorator; keys are stored in MongoDB and can be regenerated
- **Payment signature verification** — Razorpay HMAC signature verified server-side before updating plan status
- **50 MB range cap** — proxy responses capped at 50 MB per request to limit bandwidth abuse

No external authentication tokens or secrets are stored in source code. The `.env` file is excluded from git via `.gitignore`.

---

## Performance & Architecture Notes

- **Parallel chunk uploads**: files above 19 MB are split and uploaded with up to 4 concurrent workers. Each worker tracks its own byte progress independently; the totals are aggregated under a lock.
- **Streaming delivery**: file content is never buffered in Flask memory. The proxy response uses `stream_with_context(req.iter_content(chunk_size=1 MB))`.
- **Telegram CDN link cache**: `getFile` API calls are cached per Telegram `file_id` for 50 minutes (TTL = 3000 s), since Telegram CDN links are valid for approximately 1 hour.
- **Persistent HTTP session**: `TelegramStorage` creates a single `requests.Session` instance that is reused across all Telegram API calls, keeping connections alive.
- **Retry with backoff**: each `sendDocument` call retries up to 3 times with exponential backoff (`2^attempt` seconds) on failure.
- **Upload status cleanup**: entries older than 10 minutes are evicted from the in-memory `UPLOAD_STATUSES` dict on each new upload request.

### Architectural limitation

All file downloads are proxied through your Flask server. Telegram's CDN serves the content, but the bytes flow through your process before reaching the client. This means download bandwidth scales with your server's outbound capacity, not Telegram's CDN capacity. There is no way to give the client a direct, signed CDN URL due to how Telegram's bot file links work.

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend | Flask 3.0 |
| Database | MongoDB (via Flask-PyMongo) |
| Storage | Telegram Bot API |
| Authentication | Phone.Email OTP |
| Payments | Razorpay |
| Frontend | Tailwind CSS (CDN), GSAP, Lenis |
| HTTP client | requests + requests-toolbelt |

---

## Limitations

- Download and upload speed depends on Telegram API rate limits and CDN performance
- All traffic is proxied — no direct CDN links to clients
- Telegram imposes a 2 GB limit per individual file part
- Not suitable as a production replacement for dedicated object storage (S3, R2, GCS, etc.)
- The Telegram link cache is in-process memory; it resets on server restart and is not shared across workers
- `UPLOAD_STATUSES` is also in-process memory — multi-worker/multi-process deployments would need an external store (e.g. Redis) for progress tracking

---

## License

No license file is currently included in this repository. Before making this project public, choose a license and add a `LICENSE` file. The [choosealicense.com](https://choosealicense.com) site can help you pick one appropriate for your goals.
