from flask import Flask
import os
import secrets

from config import SECRET_KEY, MONGO_URI
from extensions import mongo, csrf, get_user
from utils.helpers import format_size


def create_app():
    app = Flask(__name__)

    # --- Configuration ---
    app.secret_key = SECRET_KEY
    if not app.secret_key or app.secret_key == "super_secret_key":
        app.secret_key = secrets.token_hex(32)

    app.config["MONGO_URI"] = MONGO_URI

    # --- Initialize Extensions ---
    mongo.init_app(app)
    csrf.init_app(app)

    # --- Test MongoDB Connection ---
    with app.app_context():
        try:
            mongo.cx.server_info()
            print("MongoDB Connected")
        except Exception as e:
            print(f"MongoDB Connection Failed: {e}")

    # --- Register Blueprints ---
    from routes.auth import auth_bp
    from routes.files import files_bp
    from routes.api import api_bp
    from routes.billing import billing_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(files_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(billing_bp)

    # --- Context Processor (makes user & format_size available in all templates) ---
    @app.context_processor
    def inject_user():
        return dict(user=get_user(), format_size=format_size)

    return app


app = create_app()

if __name__ == '__main__':
    app.run(debug=True, port=5000)
