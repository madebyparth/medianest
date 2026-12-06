# MediaNest

> **Telegram-backed media storage with chunked uploads, streaming delivery, and a REST API.**

MediaNest is a self-hosted media hosting experiment that uses the **Telegram Bot API as its underlying storage layer**. It wraps Telegram with the pieces expected from a usable storage service: automatic chunking, concurrent uploads, metadata management, HTTP Range streaming, user accounts, and an authenticated developer API.

![MediaNest landing page](assets/screenshots/landing.png)

## The experiment

Object storage is normally the obvious choice for a file-hosting service. MediaNest deliberately takes the less obvious route.

When a file is uploaded, MediaNest validates it and sends it to a private Telegram channel or group. Files that exceed the application's per-part threshold are split into **19 MB chunks** and uploaded concurrently. MongoDB stores the metadata required to map a MediaNest file back to its Telegram parts.

On download, MediaNest acts as the abstraction layer again: it finds the correct Telegram part for the requested byte range, resolves its Telegram file URL, and streams the data back to the client.

```text
                  ┌─────────────────────┐
                  │   Browser / Client  │
                  └──────────┬──────────┘
                             │
                    Web UI / REST API
                             │
                             ▼
                  ┌─────────────────────┐
                  │        Flask        │
                  │ Routes + File Layer │
                  └─────┬──────────┬────┘
                        │          │
                metadata│          │files
                        ▼          ▼
                ┌──────────┐  ┌─────────────────┐
                │ MongoDB  │  │ Telegram Bot API│
                └──────────┘  └─────────────────┘
```

The goal is not to claim Telegram is better than S3, R2, or GCS. It isn't. MediaNest explores what happens when a messaging platform is treated as a storage primitive and a conventional file-service interface is built around it.

## What MediaNest does

### Storage

- Stores uploaded media through the Telegram Bot API.
- Splits larger files into 19 MB parts.
- Uploads multiple chunks concurrently with a worker pool.
- Tracks every Telegram `file_id` and `message_id` in MongoDB.
- Retries failed chunk uploads with exponential backoff.
- Reuses HTTP connections through a persistent session.

### Delivery

- Streams files instead of buffering complete downloads in application memory.
- Supports HTTP `Range` requests for media playback and seeking.
- Maps requested byte ranges to the correct Telegram-backed chunk.
- Temporarily caches resolved Telegram file links to reduce repeated API calls.
- Caps individual range responses to limit abusive oversized requests.

### Application

- Phone OTP authentication.
- Anonymous uploads that can be claimed after login.
- Paginated file-management dashboard.
- Storage usage accounting and plan limits.
- Per-file views and likes.
- Optional Razorpay premium billing.
- Role-protected admin functionality.

### Developer API

- Per-user API keys.
- Upload, list, inspect, and delete endpoints.
- Account and storage-usage endpoint.
- API-key regeneration from the developer interface.

## Screenshots

### MediaNest

### Authentication

![MediaNest Login](assets/screenshots/login.png)

### Premium Plans

![MediaNest Pricing](assets/screenshots/billing.png)

</details>

> **Tip for contributors:** dashboard, active-upload, file-view, and developer API screenshots would make useful additions to this section.

## Under the hood

### Upload Pipeline

```mermaid
flowchart TD
    A[Client Upload] --> B[Validate File]
    B --> C[Check User Limits]
    C --> D{File over 19 MB?}

    D -->|No| E[Upload Directly]
    D -->|Yes| F[Split into 19 MB Chunks]

    F --> G[Parallel Upload Workers]
    G --> H[Telegram Bot API]
    E --> H

    H --> I[Collect Telegram File IDs]
    I --> J[(Store Metadata in MongoDB)]
```

The web interface and REST API share the same core upload logic. Before storage, MediaNest:

1. Sanitizes the incoming filename with `secure_filename`.
2. Reads the file header and validates its actual media MIME type using `filetype`.
3. Checks file-size, daily-upload, and storage limits for the current plan.
4. Initializes progress tracking when a `task_id` is supplied.
5. Passes the file to the Telegram storage layer.
6. Stores the returned Telegram identifiers and file metadata in MongoDB.
7. Atomically updates the user's storage usage.

For chunked uploads, progress from concurrent workers is aggregated so the frontend can display overall percentage, speed, ETA, transferred bytes, and part information.

### Streaming Pipeline

```mermaid
flowchart LR
    A[Client] -->|Request file or byte range| B[MediaNest]
    B -->|Find file parts| C[(MongoDB)]
    C --> B
    B -->|Fetch required chunk| D[Telegram]
    D -->|Stream bytes| B
    B -->|HTTP 206 Partial Content| A
```

A request does not require MediaNest to reconstruct the complete original file first. The proxy identifies the part containing the requested starting byte and streams that part using an HTTP `206 Partial Content` response. This is what allows compatible browsers and media players to seek through hosted content.

Resolved Telegram links are cached temporarily because repeatedly resolving the same `file_id` adds unnecessary API overhead.

## REST API

All `/api/v1/*` endpoints require an API key:

```http
x-api-key: YOUR_API_KEY
```

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `POST` | `/api/v1/upload` | Upload a media file |
| `GET` | `/api/v1/list` | List files owned by the authenticated user |
| `GET` | `/api/v1/files/<id>` | Retrieve metadata for one owned file |
| `DELETE` | `/api/v1/delete/<id>` | Delete an owned file |
| `GET` | `/api/v1/me` | Retrieve account, plan, and storage information |

### Upload

```bash
curl -X POST http://127.0.0.1:5000/api/v1/upload \
  -H "x-api-key: YOUR_API_KEY" \
  -F "file=@video.mp4"
```

Example response:

```json
{
  "success": true,
  "file": {
    "id": "FILE_ID",
    "name": "video.mp4",
    "url": "http://127.0.0.1:5000/view/FILE_ID",
    "download_url": "http://127.0.0.1:5000/proxy/FILE_ID"
  }
}
```

### List files

```bash
curl "http://127.0.0.1:5000/api/v1/list?limit=10&skip=0" \
  -H "x-api-key: YOUR_API_KEY"
```

### File metadata

```bash
curl http://127.0.0.1:5000/api/v1/files/FILE_ID \
  -H "x-api-key: YOUR_API_KEY"
```

### Delete

```bash
curl -X DELETE http://127.0.0.1:5000/api/v1/delete/FILE_ID \
  -H "x-api-key: YOUR_API_KEY"
```

## Codebase

MediaNest keeps HTTP concerns, reusable file operations, and Telegram-specific storage logic separate without introducing unnecessary abstraction layers.

```text
MediaNest/
├── app.py                  # Application factory and Blueprint registration
├── config.py               # Configuration and plan definitions
├── extensions.py           # Shared Flask extensions and DB/user helpers
├── requirements.txt
├── .env.example
│
├── routes/
│   ├── auth.py             # Authentication and OTP flow
│   ├── files.py            # Web UI, uploads, proxy, views and file management
│   ├── api.py              # Developer tools and /api/v1 endpoints
│   └── billing.py          # Razorpay billing flow
│
├── services/
│   └── file_service.py     # Shared upload/delete logic and progress tracking
│
├── utils/
│   ├── storage.py          # Telegram storage, chunking and upload logic
│   └── helpers.py          # Shared formatting/validation helpers
│
├── templates/              # Jinja2 templates
└── assets/
    └── screenshots/
```

## Run it locally

### Prerequisites

You will need:

- Python 3.10 or newer
- MongoDB
- A Telegram bot
- A private Telegram channel or group that the bot can access
- Phone.Email credentials for OTP authentication
- Razorpay credentials if you want to use the billing flow

### Setup

Clone the repository:

```bash
git clone https://github.com/madebyparth/medianest.git
cd medianest
```

Create a virtual environment:

```bash
python -m venv venv
```

Activate it on Windows:

```powershell
venv\Scripts\activate
```

Or on macOS/Linux:

```bash
source venv/bin/activate
```

Install the project dependencies:

```bash
pip install -r requirements.txt
```

Copy `.env.example` to `.env`, then configure the environment:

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
| --- | --- |
| `SECRET_KEY` | Stable secret used to sign Flask sessions. Share this value across deployment replicas. Local development can use the generated key in `instance/session.key`. |
| `SESSION_COOKIE_SECURE` | Set to `true` for an HTTPS deployment. Leave at `false` for local HTTP development. |
| `TRUSTED_HOSTS` | Comma-separated hostnames that can serve the app. Set this to your public hostname in production. |
| `MONGO_URI` | MongoDB connection URI |
| `TELEGRAM_BOT_TOKEN` | Token for the Telegram bot used by the storage layer |
| `TELEGRAM_CHAT_ID` | ID of the private Telegram channel/group used for storage |
| `RAZORPAY_KEY` | Razorpay key used by the optional billing flow |
| `RAZORPAY_SECRET` | Razorpay secret used for server-side payment verification |
| `PHONE_EMAIL_CLIENT_ID` | Phone.Email client ID used for OTP authentication |

Sign-in persists for seven days after the last active visit or action in MediaNest.

Start the development server:

```bash
python app.py
```

Then open:

```text
http://127.0.0.1:5000
```

## Security model

MediaNest currently includes:

- Werkzeug password hashing.
- Flask-WTF CSRF protection for browser form routes.
- API-key authentication for the REST API.
- Ownership checks for file-management API operations.
- Administrator role checks for privileged functionality.
- Magic-byte media validation using `filetype`.
- Filename sanitization using `secure_filename`.
- Server-side Razorpay payment-signature verification.
- A maximum size for individual proxy range responses.

The API routes are explicitly CSRF-exempt because they authenticate using an API key rather than relying on browser form submissions.

This is still an experimental self-hosted project. Anyone deploying it publicly should independently review its authentication, rate limiting, reverse-proxy configuration, dependency security, Telegram usage constraints, and infrastructure.

## Engineering tradeoffs

Telegram is the feature that makes MediaNest interesting—and its biggest constraint.

### What the architecture gains

- An unconventional remote storage backend without keeping uploaded file bodies on the Flask server.
- A useful abstraction exercise around chunking, metadata, retries, streaming, and range delivery.
- A single storage layer that can be accessed by both the web application and REST API.

### What it gives up

- Upload and download performance depends on Telegram.
- MediaNest cannot provide the guarantees of dedicated object storage.
- Download traffic passes through the Flask proxy, making server bandwidth a potential bottleneck.
- Large uploads require multiple Telegram messages.
- Telegram API behavior or limits may change independently of MediaNest.
- Telegram-link caching is currently in-process memory and is not shared between workers.
- Upload-progress state is also in-process; multi-process deployments would need a shared store such as Redis.

Those limitations are intentional to document rather than hide. MediaNest is best understood as an engineering project exploring a weird but functional storage architecture.

## Tech stack

| Layer | Technology |
| --- | --- |
| Backend | Flask |
| Database | MongoDB / Flask-PyMongo |
| Storage | Telegram Bot API |
| Authentication | Phone.Email OTP |
| Payments | Razorpay |
| Frontend | Jinja2, Tailwind CSS, GSAP, Lenis |
| HTTP | Requests, Requests-Toolbelt |

## License

MediaNest is available under the **MIT License**. See the `LICENSE` file for details.
