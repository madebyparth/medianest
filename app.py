from hashlib import sha256
from pathlib import Path
import secrets

from flask import Flask, request

from config import SECRET_KEY, MONGO_URI
from extensions import mongo, csrf, get_user
from utils.helpers import format_size


def create_app():
    app = Flask(__name__)

    app.secret_key = SECRET_KEY
    if not app.secret_key or app.secret_key == "super_secret_key":
        app.secret_key = secrets.token_hex(32)

    app.config["MONGO_URI"] = MONGO_URI

    static_root = Path(app.static_folder)
    static_versions = {
        path.relative_to(static_root).as_posix(): sha256(path.read_bytes()).hexdigest()[:16]
        for path in static_root.rglob('*') if path.is_file()
    }

    @app.url_defaults
    def version_static_asset(endpoint, values):
        if not app.debug and endpoint == 'static' and values.get('filename') in static_versions:
            values.setdefault('v', static_versions[values['filename']])

    @app.after_request
    def cache_static_asset(response):
        if request.endpoint != 'static' or response.status_code not in {200, 206, 304}:
            return response
        filename = request.view_args['filename']
        version = static_versions.get(filename)
        if not app.debug and version and request.args.get('v') == version:
            response.cache_control.no_cache = False
            response.cache_control.public = True
            response.cache_control.max_age = 31536000
            response.cache_control.immutable = True
        elif filename.endswith('.woff2'):
            response.cache_control.no_cache = False
            response.cache_control.public = True
            response.cache_control.max_age = 86400
        return response

    mongo.init_app(app)
    csrf.init_app(app)

    with app.app_context():
        try:
            mongo.cx.server_info()
            print("MongoDB Connected")
        except Exception as e:
            print(f"MongoDB Connection Failed: {e}")

    from routes.auth import auth_bp
    from routes.files import files_bp
    from routes.api import api_bp
    from routes.billing import billing_bp
    from services.deletion_service import install_deletion_worker

    app.register_blueprint(auth_bp)
    app.register_blueprint(files_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(billing_bp)
    install_deletion_worker(app)

    @app.context_processor
    def inject_user():
        return dict(user=get_user(), format_size=format_size)

    return app


app = create_app()

if __name__ == '__main__':
    app.run(debug=True, port=5000)
