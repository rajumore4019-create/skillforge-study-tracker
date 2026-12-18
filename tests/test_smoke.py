
from app import create_app, db


def test_app_starts_and_register_page_loads(tmp_path):
    app = create_app({
        "TESTING": True,
        "WTF_CSRF_ENABLED": False,
        "SECRET_KEY": "test-secret",
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}",
    })

    with app.app_context():
        db.create_all()

    client = app.test_client()

    response = client.get("/register")

    assert response.status_code == 200
    assert b"Create your account" in response.data

