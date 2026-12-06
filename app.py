from datetime import timedelta
from hashlib import sha256
import os
from pathlib import Path
import secrets
from tempfile import NamedTemporaryFile

from flask import Flask, Request, abort, jsonify, request, session
from werkzeug.sansio.utils import host_is_trusted

from config import SECRET_KEY, MONGO_URI, PLANS, SESSION_COOKIE_SECURE, TRUSTED_HOSTS
from extensions import mongo, csrf, get_db, get_user
from utils.helpers import format_size


PASSIVE_SESSION_ENDPOINTS = {
    'static',
    'files.file_thumbnail',
    'files.proxy_file',
    'files.upload_status_route',
    'files.increment_views',
}

class MediaNestRequest(Request):
    @property
    def max_content_length(self):
        return getattr(self, 'upload_limit', super().max_content_length)


def session_signing_key(instance_path):
    if SECRET_KEY and SECRET_KEY not in {'super_secret_key', 'your-long-random-secret-key-here'}:
        return SECRET_KEY

    directory = Path(instance_path)
    directory.mkdir(parents=True, exist_ok=True)
    key_path = directory / 'session.key'
    if not key_path.exists():
        # Publish a complete key atomically so concurrent workers use the same value.
        with NamedTemporaryFile(mode='w', encoding='ascii', dir=directory, delete=False) as key_file:
            key_file.write(secrets.token_hex(32))
        temporary_key = Path(key_file.name)
        try:
            if os.name == 'nt':
                temporary_key.rename(key_path)
            else:
                os.link(temporary_key, key_path)
        except FileExistsError:
            pass
        finally:
            temporary_key.unlink(missing_ok=True)
    return key_path.read_text(encoding='ascii').strip()


def create_app():
    app = Flask(__name__)
    app.request_class = MediaNestRequest

    app.config.update(
        SECRET_KEY=session_signing_key(app.instance_path),
        MONGO_URI=MONGO_URI,
        PERMANENT_SESSION_LIFETIME=timedelta(days=7),
        SESSION_REFRESH_EACH_REQUEST=False,
        SESSION_COOKIE_SAMESITE='Lax',
        SESSION_COOKIE_SECURE=SESSION_COOKIE_SECURE,
        MAX_CONTENT_LENGTH=64 * 1024,
    )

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

    @app.before_request
    def bound_browser_requests():
        if TRUSTED_HOSTS and not host_is_trusted(request.host, TRUSTED_HOSTS):
            abort(400)
        if request.endpoint == 'files.upload_file':
            user = get_user()
            plan_name = user.get('plan', 'free_reg') if user else 'free_no_reg'
            plan = PLANS.get(plan_name, PLANS['free_reg'])
            request.upload_limit = plan['max_file_size'] + 1024 * 1024
        elif request.endpoint == 'api.api_upload':
            request.upload_limit = PLANS['premium']['max_file_size'] + 1024 * 1024
        if request.content_length is not None and request.content_length > request.max_content_length:
            abort(413)

    csrf.init_app(app)

    @app.errorhandler(413)
    def request_too_large(error):
        if request.path.startswith('/api/') or request.endpoint == 'files.upload_file':
            return jsonify(error='Request exceeds the upload limit.'), 413
        return error

    @app.after_request
    def security_headers(response):
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        if response.mimetype == 'text/html' and request.endpoint != 'static':
            response.headers.setdefault('X-Frame-Options', 'DENY')
            if request.blueprint in {'auth', 'billing', 'api'} or 'user_id' in session:
                response.cache_control.no_store = True
        if request.path.startswith('/api/'):
            response.cache_control.no_store = True
        return response

    @app.before_request
    def refresh_active_session():
        if (
            not request.endpoint
            or request.endpoint in PASSIVE_SESSION_ENDPOINTS
            or request.method in {'HEAD', 'OPTIONS'}
            or request.path.startswith('/api/v1/')
        ):
            return
        if 'user_id' in session:
            session.permanent = True
            session.modified = True

    with app.app_context():
        try:
            mongo.cx.server_info()
            get_db().login_challenges.create_index('expires_at', expireAfterSeconds=0)
            get_db().request_limits.create_index('expires_at', expireAfterSeconds=0)
            print("MongoDB Connected")
        except Exception:
            app.logger.warning('MongoDB connection or security index setup failed.')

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
    app.run(debug=os.getenv('FLASK_DEBUG') == '1', port=5000)
