"""TCP Platform - Core Tests."""
import json
import pytest
from app.models import User, Course, Task, Notification


# ──────────────────────────────────────────
# HEALTH CHECK
# ──────────────────────────────────────────
class TestHealth:
    def test_health_endpoint(self, client, db):
        response = client.get('/api/health')
        assert response.status_code == 200
        data = response.get_json()
        assert data['status'] in ('healthy', 'degraded')
        assert data['version'] == '12.0.0'


# ──────────────────────────────────────────
# AUTHENTICATION
# ──────────────────────────────────────────
class TestAuth:
    def test_login_page_loads(self, client, db):
        response = client.get('/login')
        assert response.status_code == 200

    def test_register_page_loads(self, client, db):
        response = client.get('/register')
        assert response.status_code == 200

    def test_register_new_user(self, client, db):
        response = client.post('/register', data={
            'email': 'new@test.com',
            'first_name': 'New',
            'last_name': 'User',
            'password': 'Password1',
            'confirm_password': 'Password1',
        }, follow_redirects=True)
        assert response.status_code == 200
        user = User.query.filter_by(email='new@test.com').first()
        assert user is not None
        assert user.role == 'intern'

    def test_register_weak_password(self, client, db):
        response = client.post('/register', data={
            'email': 'weak@test.com',
            'first_name': 'Weak',
            'last_name': 'User',
            'password': 'short',
            'confirm_password': 'short',
        }, follow_redirects=True)
        assert b'at least 8 characters' in response.data

    def test_register_duplicate_email(self, client, db, intern_user):
        response = client.post('/register', data={
            'email': 'intern@test.com',
            'first_name': 'Dup',
            'last_name': 'User',
            'password': 'Password1',
            'confirm_password': 'Password1',
        }, follow_redirects=True)
        assert b'already registered' in response.data

    def test_login_valid(self, client, intern_user):
        response = client.post('/login', data={
            'email': 'intern@test.com',
            'password': 'Intern@1234',
        }, follow_redirects=True)
        assert response.status_code == 200

    def test_login_invalid_password(self, client, intern_user):
        response = client.post('/login', data={
            'email': 'intern@test.com',
            'password': 'WrongPass1',
        }, follow_redirects=True)
        assert b'Invalid' in response.data

    def test_login_nonexistent_user(self, client, db):
        response = client.post('/login', data={
            'email': 'nobody@test.com',
            'password': 'Whatever1',
        }, follow_redirects=True)
        assert b'Invalid' in response.data

    def test_logout(self, auth_client):
        response = auth_client.get('/logout', follow_redirects=True)
        assert response.status_code == 200


# ──────────────────────────────────────────
# USER MODEL
# ──────────────────────────────────────────
class TestUserModel:
    def test_password_hashing(self, db):
        user = User(email='hash@test.com', first_name='A', last_name='B', role='intern')
        user.set_password('TestPass1')
        assert user.check_password('TestPass1')
        assert not user.check_password('WrongPass')

    def test_password_hash_not_plaintext(self, db):
        user = User(email='plain@test.com', first_name='A', last_name='B', role='intern')
        user.set_password('MySecret1')
        assert user.password_hash != 'MySecret1'

    def test_full_name(self, db):
        user = User(email='name@test.com', first_name='John', last_name='Doe', role='intern')
        assert user.full_name == 'John Doe'

    def test_is_admin(self, admin_user):
        assert admin_user.is_admin()

    def test_intern_not_admin(self, intern_user):
        assert not intern_user.is_admin()

    def test_account_lockout(self, db, intern_user):
        for _ in range(5):
            intern_user.record_failed_login()
        assert intern_user.is_locked()


# ──────────────────────────────────────────
# DASHBOARD
# ──────────────────────────────────────────
class TestDashboard:
    def test_dashboard_requires_auth(self, client, db):
        response = client.get('/dashboard')
        assert response.status_code == 302

    def test_dashboard_loads_for_intern(self, auth_client):
        response = auth_client.get('/dashboard')
        assert response.status_code == 200

    def test_admin_dashboard_loads(self, admin_client):
        response = admin_client.get('/admin/')
        assert response.status_code == 200


# ──────────────────────────────────────────
# JWT API
# ──────────────────────────────────────────
class TestJWTApi:
    def test_get_token(self, client, intern_user):
        response = client.post('/api/auth/token',
                               data=json.dumps({'email': 'intern@test.com', 'password': 'Intern@1234'}),
                               content_type='application/json')
        assert response.status_code == 200
        data = response.get_json()
        assert 'token' in data
        assert data['user']['email'] == 'intern@test.com'

    def test_get_token_invalid_creds(self, client, db):
        response = client.post('/api/auth/token',
                               data=json.dumps({'email': 'wrong@test.com', 'password': 'Wrong1'}),
                               content_type='application/json')
        assert response.status_code == 401

    def test_jwt_me_endpoint(self, client, intern_user):
        # Get token first
        resp = client.post('/api/auth/token',
                           data=json.dumps({'email': 'intern@test.com', 'password': 'Intern@1234'}),
                           content_type='application/json')
        token = resp.get_json()['token']

        # Use token
        response = client.get('/api/auth/me',
                              headers={'Authorization': f'Bearer {token}'})
        assert response.status_code == 200
        assert response.get_json()['email'] == 'intern@test.com'

    def test_jwt_expired_or_invalid(self, client, db):
        response = client.get('/api/auth/me',
                              headers={'Authorization': 'Bearer invalid-token'})
        assert response.status_code == 401


# ──────────────────────────────────────────
# SEARCH
# ──────────────────────────────────────────
class TestSearch:
    def test_search_requires_auth(self, client, db):
        response = client.get('/api/search?q=test')
        assert response.status_code in (302, 401)

    def test_search_returns_results(self, auth_client, db):
        course = Course(title='Python Basics', description='Learn Python',
                        video_url='https://youtube.com/test', credits=10)
        db.session.add(course)
        db.session.commit()

        response = auth_client.get('/api/search?q=Python')
        assert response.status_code == 200
        data = response.get_json()
        assert data['count'] >= 1

    def test_search_short_query(self, auth_client):
        response = auth_client.get('/api/search?q=a')
        data = response.get_json()
        assert data['results'] == []


# ──────────────────────────────────────────
# NOTIFICATIONS
# ──────────────────────────────────────────
class TestNotifications:
    def test_notification_creation(self, db, intern_user):
        from app.models import create_notification
        notif = create_notification(intern_user.id, 'Test', 'Test message')
        assert notif.id is not None
        assert notif.is_read is False

    def test_notification_count_api(self, auth_client, db, intern_user):
        from app.models import create_notification
        create_notification(intern_user.id, 'Test1', 'Msg1')
        create_notification(intern_user.id, 'Test2', 'Msg2')

        response = auth_client.get('/api/notifications/count')
        assert response.status_code == 200
        data = response.get_json()
        assert data['notifications'] >= 2
