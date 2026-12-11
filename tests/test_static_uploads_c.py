"""c: frontend/static + /static/... unchanged + /static/uploads unmoved + /static/css."""
import os

from app import app


def test_static_css_still_served(client):
    rv = client.get('/static/css/devconnect.css')
    assert rv.status_code == 200
    rv = client.get('/static/favicon.svg')
    assert rv.status_code == 200


def test_static_uploads_old_address(client):
    updir = app.config['STATIC_UPLOADS_FOLDER']
    os.makedirs(updir, exist_ok=True)
    name = 'test_uploaded_image_c.png'
    p = os.path.join(updir, name)
    with open(p, 'wb') as f:
        f.write(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82')
    try:
        rv = client.get(f'/static/uploads/{name}')
        assert rv.status_code == 200
        rv.close()
    finally:
        try:
            os.remove(p)
        except OSError:
            pass


def test_static_uploads_folder_not_under_frontend():
    assert app.config['STATIC_UPLOADS_FOLDER'].endswith(os.path.join('static', 'uploads'))
    assert 'frontend' not in app.config['STATIC_UPLOADS_FOLDER']
