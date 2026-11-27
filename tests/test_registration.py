"""
Tests for GRIDNETX Self-Registration and Immediate Viewer Onboarding.
Covers:
- Self-registration with username, email, password, and confirm password
- Automatic assignment of 'viewer' role and immediate activation (no approval needed)
- Immediate login with new credentials
- Email address persistence in the User model
- Integration with critical alert email notifications
- Protection against role tampering (cannot inject 'admin' or 'operator')
- Access control enforcement (403 on admin/operator endpoints)
- Input validation (missing fields, invalid emails, duplicates, weak passwords, mismatch)
- Preservation of existing admin/operator accounts and permissions
"""

import unittest.mock as mock
import pytest


def test_registration_page_renders_email_field(client):
    """The registration page must include username, email, password, and confirm password fields."""
    res = client.get('/register')
    assert res.status_code == 200
    html = res.data.decode('utf-8')
    assert 'name="username"' in html
    assert 'name="email"' in html
    assert 'name="password"' in html
    assert 'name="confirm_password"' in html
    assert 'Create Account' in html


def test_successful_self_registration_immediate_active_viewer(client, db_session):
    """
    Register a new user:
    - role is automatically 'viewer'
    - is_active is True immediately (no admin approval needed)
    - email is saved
    - user can immediately sign in
    """
    from app import User

    res = client.post('/register', data={
        'username': 'alice_viewer',
        'email': 'alice@example.com',
        'password': 'StrongPassword123!',
        'confirm_password': 'StrongPassword123!',
    }, follow_redirects=True)

    assert res.status_code == 200
    html = res.data.decode('utf-8')
    assert 'Account created successfully' in html

    # Verify database state
    user = db_session.query(User).filter_by(username='alice_viewer').first()
    assert user is not None
    assert user.username == 'alice_viewer'
    assert user.email == 'alice@example.com'
    assert user.role == 'viewer'
    assert user.is_active is True
    assert user.check_password('StrongPassword123!') is True

    # Immediate login check
    login_res = client.post('/login', data={
        'username': 'alice_viewer',
        'password': 'StrongPassword123!',
    }, follow_redirects=True)
    assert login_res.status_code == 200
    login_html = login_res.data.decode('utf-8')
    assert 'alice_viewer' in login_html
    assert 'Sign In' not in login_html


def test_duplicate_username_rejected(client, db_session):
    """Duplicate usernames must be rejected with a 400 error and helpful message."""
    from app import User

    existing = User(username='taken_user', role='viewer', is_active=True, email='taken@example.com')
    existing.set_password('Password123!')
    db_session.add(existing)
    db_session.commit()

    res = client.post('/register', data={
        'username': 'taken_user',
        'email': 'different_email@example.com',
        'password': 'Password123!',
        'confirm_password': 'Password123!',
    })
    assert res.status_code == 400
    html = res.data.decode('utf-8')
    assert "already taken" in html.lower()


def test_duplicate_email_rejected(client, db_session):
    """Duplicate email addresses must be rejected with a 400 error."""
    from app import User

    existing = User(username='user_one', role='viewer', is_active=True, email='shared@example.com')
    existing.set_password('Password123!')
    db_session.add(existing)
    db_session.commit()

    res = client.post('/register', data={
        'username': 'user_two',
        'email': 'shared@example.com',
        'password': 'Password123!',
        'confirm_password': 'Password123!',
    })
    assert res.status_code == 400
    html = res.data.decode('utf-8')
    assert "already registered" in html.lower()


def test_role_injection_prevented(client, db_session):
    """
    Attempting to pass role='admin' or role='operator' during self-registration
    must strictly result in a 'viewer' role.
    """
    from app import User

    # Attempt admin injection
    res = client.post('/register', data={
        'username': 'sneaky_admin',
        'email': 'sneaky_admin@example.com',
        'password': 'Password123!',
        'confirm_password': 'Password123!',
        'role': 'admin',
    }, follow_redirects=True)
    assert res.status_code == 200

    user = db_session.query(User).filter_by(username='sneaky_admin').first()
    assert user is not None
    assert user.role == 'viewer'

    # Attempt operator injection
    res2 = client.post('/register', data={
        'username': 'sneaky_op',
        'email': 'sneaky_op@example.com',
        'password': 'Password123!',
        'confirm_password': 'Password123!',
        'role': 'operator',
    }, follow_redirects=True)
    assert res2.status_code == 200

    user2 = db_session.query(User).filter_by(username='sneaky_op').first()
    assert user2 is not None
    assert user2.role == 'viewer'


def test_registered_viewer_access_control(client):
    """
    A newly registered Viewer can access dashboard, monitor, alerts, reports,
    but is strictly forbidden (403) from accessing admin user management.
    """
    # 1. Register
    client.post('/register', data={
        'username': 'bob_viewer',
        'email': 'bob@example.com',
        'password': 'StrongPassword123!',
        'confirm_password': 'StrongPassword123!',
    }, follow_redirects=True)

    # 2. Log in
    client.post('/login', data={
        'username': 'bob_viewer',
        'password': 'StrongPassword123!',
    }, follow_redirects=True)

    # 3. Allowed routes
    assert client.get('/dashboard').status_code == 200
    assert client.get('/monitor').status_code == 200
    assert client.get('/alerts').status_code == 200
    assert client.get('/reports').status_code == 200

    # 4. Forbidden administrative routes
    assert client.get('/users').status_code == 403
    assert client.get('/api/users').status_code == 403
    assert client.post('/api/users', json={'username': 'test'}).status_code == 403
    assert client.post('/api/users/1/toggle-status').status_code == 403
    assert client.post('/api/users/1/reset-password', json={'new_password': 'pass'}).status_code == 403
    assert client.post('/api/users/1/update-email', json={'email': 'x@y.com'}).status_code == 403

    # 5. Forbidden operator routes (alert acknowledgement)
    assert client.post('/api/ack_alert/1').status_code == 403


def test_registered_viewer_email_included_in_alert_notifications(client, db_session):
    """
    When a viewer registers with their email, they are immediately included
    in critical anomaly email notifications.
    """
    from email_notifications import notify_viewers_of_alert
    from app import User, Session

    # Register viewer
    client.post('/register', data={
        'username': 'charlie_alert',
        'email': 'charlie@gridmonitoring.local',
        'password': 'Password123!',
        'confirm_password': 'Password123!',
    }, follow_redirects=True)

    with mock.patch("email_notifications.send_alert_email") as mock_send:
        mock_send.return_value = {"success": True, "recipients_count": 1, "error": None}

        result = notify_viewers_of_alert(
            alert_id=8888,
            alert_type="High voltage",
            severity="critical",
            measured_value=129.5,
            unit="V",
            threshold_display="> 125.0 V",
            location="Namakkal",
            timestamp="2026-11-09T18:30:00",
            db_session_factory=Session,
            user_model=User,
        )

        assert result["success"] is True
        mock_send.assert_called_once()
        recipients = mock_send.call_args[1]["recipient_emails"]
        assert "charlie@gridmonitoring.local" in recipients


def test_registration_validation_rules(client):
    """Comprehensive validation checks: required fields, email format, password matching, length."""
    # 1. Missing email
    res = client.post('/register', data={
        'username': 'val_user1',
        'email': '',
        'password': 'Password123!',
        'confirm_password': 'Password123!',
    })
    assert res.status_code == 400
    assert "all fields are required" in res.data.decode('utf-8').lower()

    # 2. Invalid email format
    res2 = client.post('/register', data={
        'username': 'val_user2',
        'email': 'not-an-email-at-all',
        'password': 'Password123!',
        'confirm_password': 'Password123!',
    })
    assert res2.status_code == 400
    assert "valid email address" in res2.data.decode('utf-8').lower()

    # 3. Passwords mismatch
    res3 = client.post('/register', data={
        'username': 'val_user3',
        'email': 'val3@example.com',
        'password': 'Password123!',
        'confirm_password': 'DifferentPassword456!',
    })
    assert res3.status_code == 400
    assert "do not match" in res3.data.decode('utf-8').lower()

    # 4. Password too short (< 8 chars)
    res4 = client.post('/register', data={
        'username': 'val_user4',
        'email': 'val4@example.com',
        'password': 'short',
        'confirm_password': 'short',
    })
    assert res4.status_code == 400
    assert "at least 8 characters" in res4.data.decode('utf-8').lower()

    # 5. Username too short (< 3 chars)
    res5 = client.post('/register', data={
        'username': 'ab',
        'email': 'val5@example.com',
        'password': 'Password123!',
        'confirm_password': 'Password123!',
    })
    assert res5.status_code == 400
    assert "between 3 and 50 characters" in res5.data.decode('utf-8').lower()

    # 6. Username invalid characters
    res6 = client.post('/register', data={
        'username': 'invalid user!',
        'email': 'val6@example.com',
        'password': 'Password123!',
        'confirm_password': 'Password123!',
    })
    assert res6.status_code == 400
    assert "letters, numbers, and underscores" in res6.data.decode('utf-8').lower()


def test_existing_admin_and_operator_permissions_unchanged(client, db_session):
    """Ensure existing Administrator and Operator roles and permissions remain completely intact."""
    from app import User

    # Create admin and operator
    admin = User(username='legacy_admin', role='admin', is_active=True, email='admin@gridnetx.local')
    admin.set_password('AdminPass123!')
    operator = User(username='legacy_operator', role='operator', is_active=True, email='op@gridnetx.local')
    operator.set_password('OperatorPass123!')
    db_session.add_all([admin, operator])
    db_session.commit()

    # Admin can access /users
    client.post('/login', data={'username': 'legacy_admin', 'password': 'AdminPass123!'}, follow_redirects=True)
    assert client.get('/users').status_code == 200
    client.post('/logout')

    # Operator can access dashboard but cannot access /users
    client.post('/login', data={'username': 'legacy_operator', 'password': 'OperatorPass123!'}, follow_redirects=True)
    assert client.get('/dashboard').status_code == 200
    assert client.get('/users').status_code == 403

