import os
from dotenv import load_dotenv

load_dotenv()

# --- Flask / Security ---
SECRET_KEY = os.getenv("SECRET_KEY")

# --- MongoDB ---
MONGO_URI = os.getenv("MONGO_URI")

# --- Razorpay ---
RAZORPAY_KEY = os.getenv("RAZORPAY_KEY")
RAZORPAY_SECRET = os.getenv("RAZORPAY_SECRET")

# --- Telegram ---
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# --- Phone.Email OTP ---
PHONE_EMAIL_CLIENT_ID = os.getenv("PHONE_EMAIL_CLIENT_ID")
PHONE_EMAIL_BASE_URL = "https://auth.phone.email"

# --- Allowed Extensions ---
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'svg', 'mp4', 'webm', 'mov', 'avi', 'mkv', 'mp3', 'wav', 'ogg', 'm4a'}

# --- Plans ---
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
