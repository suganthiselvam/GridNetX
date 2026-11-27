"""
Pytest shared fixtures for GridNetX test suite.
Provides a Flask test client with in-memory SQLite and CSRF disabled.
"""

import os
import sys
import pytest

# Ensure project root is importable
sys.path.insert(0, os.path.dirname(__file__))

# Use in-memory SQLite for all tests (set before importing app)
os.environ.setdefault('GRIDNETX_DATABASE_URI', 'sqlite://')
os.environ.setdefault('GRIDNETX_SECRET_KEY', 'test-secret-key-not-for-production')

# Provide dummy SMTP env vars so email_notifications can load them in tests
os.environ.setdefault('SMTP_SERVER', 'smtp.test.example.com')
os.environ.setdefault('SMTP_PORT', '587')
os.environ.setdefault('SMTP_EMAIL', 'test@example.com')
os.environ.setdefault('SMTP_PASSWORD', 'test-password-dummy')
os.environ.setdefault('SMTP_USE_TLS', 'True')


@pytest.fixture
def app():
    """Create a fresh Flask app instance for testing."""
    from app import app as flask_app, Base, engine, Session, User

    flask_app.config['TESTING'] = True
    flask_app.config['TESTING_CSRF_DISABLED'] = True
    flask_app.config['TESTING_RATE_LIMIT_DISABLED'] = True

    # Recreate all tables fresh
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    # Seed an admin user
    db = Session()
    admin = User(username='testadmin', role='admin', is_active=True)
    admin.set_password('adminpass123')
    db.add(admin)
    db.commit()
    db.close()

    yield flask_app

    # Cleanup
    Base.metadata.drop_all(engine)


@pytest.fixture
def client(app):
    """Flask test client."""
    return app.test_client()


@pytest.fixture
def admin_client(client):
    """Test client already logged in as admin."""
    client.post('/login', data={
        'username': 'testadmin',
        'password': 'adminpass123',
    })
    return client


@pytest.fixture
def db_session():
    """Provide a raw SQLAlchemy session for direct DB operations in tests."""
    from app import Session
    session = Session()
    yield session
    session.close()

