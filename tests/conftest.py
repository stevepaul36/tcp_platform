"""TCP Platform - Test Configuration & Fixtures."""
import pytest
from app import create_app
from app.models import db as _db, User


@pytest.fixture(scope='session')
def app():
    """Create application for testing."""
    app = create_app('testing')
    yield app


@pytest.fixture(scope='function')
def db(app):
    """Create clean database for each test."""
    with app.app_context():
        _db.create_all()
        yield _db
        _db.session.rollback()
        _db.drop_all()


@pytest.fixture
def client(app, db):
    """Test client."""
    return app.test_client()


@pytest.fixture
def admin_user(db):
    """Create admin user."""
    user = User(
        email='admin@test.com',
        first_name='Admin',
        last_name='Test',
        role='admin',
        email_verified=True,
        is_active=True
    )
    user.set_password('Admin@1234')
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture
def intern_user(db):
    """Create intern user."""
    user = User(
        email='intern@test.com',
        first_name='Intern',
        last_name='Test',
        role='intern',
        email_verified=True,
        is_active=True,
        credits=50
    )
    user.set_password('Intern@1234')
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture
def auth_client(client, intern_user):
    """Authenticated test client (intern)."""
    client.post('/login', data={
        'email': 'intern@test.com',
        'password': 'Intern@1234'
    }, follow_redirects=True)
    return client


@pytest.fixture
def admin_client(client, admin_user):
    """Authenticated test client (admin)."""
    client.post('/login', data={
        'email': 'admin@test.com',
        'password': 'Admin@1234'
    }, follow_redirects=True)
    return client
