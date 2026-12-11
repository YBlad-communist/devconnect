"""File/media serving: uploads, chat media, previews.

register(app) attaches the handlers to the Flask app: same rules, same
endpoint names (url_for unchanged), no Blueprint prefix.
"""

import os

from flask import abort, request, send_from_directory
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename

from backend.app.module import Chat, chat_participants
from database import db

from backend.app.main import (limiter)

def register(app):

    # Serve static-served uploads from the unmoved uploads folder.
    @app.route('/static/uploads/<path:filename>')
    def static_uploads(filename):
        return send_from_directory(app.config['STATIC_UPLOADS_FOLDER'], filename)

    # ------------------------------
    # Files
    # ------------------------------
    @app.route('/api/chat/<int:chat_id>/media/<filename>')
    @login_required
    def chat_media(chat_id, filename):
        chat = db.session.get(Chat, chat_id)
        if not chat:
            abort(404)
        is_member = db.session.query(chat_participants).filter_by(
            chat_id=chat.id, user_id=current_user.id).first()
        if not is_member:
            abort(403)
        clean = secure_filename(filename)
        if not clean or clean != filename:
            abort(403)
        media_dir = os.path.abspath(os.path.join(app.config['UPLOAD_FOLDER'], 'chat_media'))
        file_path = os.path.join(media_dir, clean)
        if not os.path.abspath(file_path).startswith(media_dir) or not os.path.isfile(file_path):
            abort(404)
        return send_from_directory(media_dir, clean)

    @app.route('/uploads/<folder>/<filename>')
    @login_required
    def download_file(folder, filename):
        allowed_folders = {'images', 'videos', 'files', 'avatars', 'group_avatars'}
        if folder not in allowed_folders:
            abort(403)
        clean_folder = secure_filename(folder)
        clean_filename = secure_filename(filename)
        if not clean_folder or not clean_filename:
            abort(403)
        upload_dir = os.path.abspath(app.config['UPLOAD_FOLDER'])
        folder_path = os.path.join(upload_dir, clean_folder)
        if not os.path.isdir(folder_path):
            abort(404)
        file_path = os.path.join(folder_path, clean_filename)
        if not os.path.isfile(file_path):
            abort(404)
        if not os.path.abspath(file_path).startswith(upload_dir):
            abort(403)
        return send_from_directory(folder_path, clean_filename)

    @app.route('/api/file/preview')
    @login_required
    @limiter.limit("60 per minute")
    def file_preview():
        """Return the beginning of an uploaded code/text file as plain text."""
        from flask import Response
        name = request.args.get('p', '')
        uploads_dir = os.path.abspath(os.path.join(app.static_folder, 'uploads'))
        safe_name = os.path.basename(name)
        full = os.path.abspath(os.path.join(uploads_dir, safe_name))
        if not full.startswith(uploads_dir) or not os.path.isfile(full):
            return Response('', status=404)
        # Preview only the first ~50KB so huge files are cheap to view
        try:
            with open(full, 'rb') as f:
                data = f.read(51200)
        except OSError:
            return Response('', status=500)
        try:
            text = data.decode('utf-8', errors='replace')
        except Exception:
            text = repr(data)
        return Response(text, mimetype='text/plain; charset=utf-8')

