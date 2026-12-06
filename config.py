import os
from dotenv import load_dotenv

load_dotenv()
#ENV VARIABLES
SECRET_KEY = os.getenv("SECRET_KEY")
MONGO_URI = os.getenv("MONGO_URI")
RAZORPAY_KEY = os.getenv("RAZORPAY_KEY")
RAZORPAY_SECRET = os.getenv("RAZORPAY_SECRET")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
PHONE_EMAIL_CLIENT_ID = os.getenv("PHONE_EMAIL_CLIENT_ID")
PHONE_EMAIL_BASE_URL = "https://auth.phone.email"
SESSION_COOKIE_SECURE = os.getenv('SESSION_COOKIE_SECURE', 'false').lower() == 'true'
TRUSTED_HOSTS = [host.strip() for host in os.getenv('TRUSTED_HOSTS', '').split(',') if host.strip()]

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'svg', 'mp4', 'webm', 'mov', 'avi', 'mkv', 'mp3', 'wav', 'ogg', 'm4a'}
SAFE_MEDIA_TYPES = {
    'image/jpeg', 'image/png', 'image/apng', 'image/gif', 'image/webp', 'image/bmp', 'image/tiff',
    'image/avif', 'image/heic', 'image/heif', 'image/x-icon', 'image/vnd.microsoft.icon',
    'video/mp4', 'video/webm', 'video/quicktime', 'video/x-msvideo', 'video/x-matroska',
    'video/mpeg', 'video/ogg', 'video/x-m4v', 'video/x-ms-wmv', 'video/3gpp', 'video/x-flv',
    'audio/mpeg', 'audio/mp4', 'audio/aac', 'audio/opus', 'audio/x-aiff',
    'audio/ogg', 'audio/wav', 'audio/x-wav', 'audio/vnd.wave', 'audio/x-m4a',
    'audio/flac', 'audio/x-flac', 'audio/webm', 'application/ogg',
}

#PLANS
PLANS = {
    "free_no_reg": {
        "max_file_size": 5 * 1024 * 1024,
        "max_daily_uploads": 50,
        "storage_limit": None, 
        "file_expiry": 24,
        "features": ["Basic file types", "No file management"]
    },
    "free_reg": {
        "max_file_size": 50 * 1024 * 1024,
        "max_daily_uploads": 100,
        "daily_api_requests": 100,
         "file_expiry": None,
        "features": ["File management", "Higher limits"]
    },
    "premium": {
        "max_file_size": 2 * 1024 * 1024 * 1024,
        "max_daily_uploads": float('inf'),
        "total_storage": float('inf'),
        "daily_api_requests": float('inf'),
        "file_expiry": None,
        "features": ["Unlimited Storage", "Unlimited API", "Analytics", "CDN Delivery", "Priority Support"]
    }
}
