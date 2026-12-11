import io

from werkzeug.datastructures import FileStorage

PNG = b'\x89PNG\r\n\x1a\n'


def test_max_content_length_uses_max_upload_mb(tmp_path):
    from app import app
    app.config['MAX_CONTENT_LENGTH'] = 1
    app.config['MAX_DAILY_UPLOAD_MB'] = 50
    app.config['STATIC_UPLOADS_FOLDER'] = str(tmp_path)
    app.config['UPLOAD_FOLDER'] = str(tmp_path)
    with app.app_context():
        from backend.app.module import safe_save_file
        upload = FileStorage(stream=io.BytesIO(PNG + b'x' * 32), filename='big.png', content_type='image/png')
        assert safe_save_file(upload, 'test') == (None, None, None, None)
    assert list(tmp_path.iterdir()) == []


def test_fake_image_content_is_rejected(tmp_path):
    from app import app
    app.config['STATIC_UPLOADS_FOLDER'] = str(tmp_path)
    app.config['UPLOAD_FOLDER'] = str(tmp_path)
    app.config['MAX_DAILY_UPLOAD_MB'] = 50
    fake = FileStorage(stream=io.BytesIO(b'this is not a png'), filename='fake.png', content_type='image/png')
    with app.app_context():
        from backend.app.module import safe_save_file
        assert safe_save_file(fake, 'test') == (None, None, None, None)
    assert list(tmp_path.iterdir()) == []


def test_daily_quota_exceeded(tmp_path, user1):
    from app import app
    app.config['STATIC_UPLOADS_FOLDER'] = str(tmp_path)
    app.config['UPLOAD_FOLDER'] = str(tmp_path)
    app.config['MAX_DAILY_UPLOAD_MB'] = 0
    with app.test_request_context('/'):
        from flask_login import login_user
        from backend.app.module import safe_save_file
        login_user(user1)
        upload = FileStorage(stream=io.BytesIO(PNG), filename='ok.png', content_type='image/png')
        assert safe_save_file(upload, 'test') == (None, None, None, None)
    assert list(tmp_path.iterdir()) == []


def test_original_filename_not_used_in_path(tmp_path):
    from app import app
    app.config['STATIC_UPLOADS_FOLDER'] = str(tmp_path)
    app.config['UPLOAD_FOLDER'] = str(tmp_path)
    app.config['MAX_DAILY_UPLOAD_MB'] = 50
    app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024
    with app.app_context():
        from backend.app.module import safe_save_file
        upload = FileStorage(stream=io.BytesIO(PNG), filename='../../evil.png', content_type='image/png')
        url, _, _, _ = safe_save_file(upload, 'test')
    assert url.startswith('/static/uploads/test_')
    assert url.endswith('.png')
    assert 'evil' not in url
    assert len(list(tmp_path.iterdir())) == 1
