"""
Tests for GridNetX Email Notification Service.
Covers:
- SMTP configuration loading from environment
- Alert threshold evaluation for all 5 anomaly types
- HTML and plain-text template formatting (including the simulation disclaimer)
- Delivery via mocked smtplib.SMTP without sending real emails
- Error handling (SMTPAuthenticationError, SMTPException, network errors)
- Active Viewer filtering (excluding operators/admins and users without email)
- Deduplication of notifications across dashboard poll cycles
- Admin user email registration and update APIs
"""

import os
import unittest.mock as mock
import pytest
import smtplib

from email_notifications import (
    ALERT_THRESHOLDS,
    get_smtp_config,
    evaluate_reading_alerts,
    build_alert_email_html,
    build_alert_email_plain,
    send_alert_email,
    notify_viewers_of_alert,
    clear_notified_cache,
)


@pytest.fixture(autouse=True)
def reset_cache():
    """Ensure deduplication cache is fresh for every test."""
    clear_notified_cache()
    yield
    clear_notified_cache()


# ─── 1. Configuration & Credential Safety ───

def test_get_smtp_config_valid(monkeypatch):
    """Ensure SMTP configuration parses environment variables accurately."""
    monkeypatch.setenv("SMTP_SERVER", "smtp.gmail.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_EMAIL", "grid_ops@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "secret16charpass")
    monkeypatch.setenv("SMTP_USE_TLS", "True")

    cfg = get_smtp_config()
    assert cfg["server"] == "smtp.gmail.com"
    assert cfg["port"] == 587
    assert cfg["email"] == "grid_ops@example.com"
    assert cfg["password"] == "secret16charpass"
    assert cfg["use_tls"] is True


def test_get_smtp_config_missing_raises_safe_error(monkeypatch):
    """Ensure missing credentials raise ValueError without exposing partial credentials."""
    monkeypatch.delenv("SMTP_PASSWORD", raising=False)
    with pytest.raises(ValueError) as excinfo:
        get_smtp_config()
    assert "Incomplete SMTP configuration" in str(excinfo.value)
    # Ensure sensitive values are not in the error message
    assert "secret" not in str(excinfo.value).lower()


def test_get_smtp_config_invalid_port(monkeypatch):
    """Ensure non-numeric port raises ValueError."""
    monkeypatch.setenv("SMTP_SERVER", "smtp.gmail.com")
    monkeypatch.setenv("SMTP_PORT", "not_a_number")
    monkeypatch.setenv("SMTP_EMAIL", "test@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "pass123")
    with pytest.raises(ValueError) as excinfo:
        get_smtp_config()
    assert "SMTP_PORT must be an integer" in str(excinfo.value)


# ─── 2. Threshold Evaluation ───

def test_evaluate_reading_normal_conditions():
    """Nominal readings should trigger zero alerts."""
    normal_reading = {
        "voltage": 120.0,
        "current": 8.0,
        "power": 960.0,
        "frequency": 60.0,
    }
    alerts = evaluate_reading_alerts(normal_reading)
    assert len(alerts) == 0


def test_evaluate_reading_high_voltage():
    """Voltage > 125.0 V triggers High voltage critical alert."""
    reading = {"voltage": 128.5, "current": 8.0, "power": 1028.0, "frequency": 60.0}
    alerts = evaluate_reading_alerts(reading)
    types = [a["alert_type"] for a in alerts]
    assert "High voltage" in types
    hv = next(a for a in alerts if a["alert_type"] == "High voltage")
    assert hv["severity"] == "critical"
    assert hv["measured_value"] == 128.5
    assert hv["unit"] == "V"


def test_evaluate_reading_low_voltage():
    """Voltage < 112.0 V triggers Low voltage critical alert."""
    reading = {"voltage": 109.2, "current": 8.0, "power": 873.6, "frequency": 60.0}
    alerts = evaluate_reading_alerts(reading)
    types = [a["alert_type"] for a in alerts]
    assert "Low voltage" in types
    lv = next(a for a in alerts if a["alert_type"] == "Low voltage")
    assert lv["severity"] == "critical"
    assert lv["measured_value"] == 109.2


def test_evaluate_reading_high_current():
    """Current > 12.0 A triggers High current critical alert."""
    reading = {"voltage": 120.0, "current": 14.2, "power": 1704.0, "frequency": 60.0}
    alerts = evaluate_reading_alerts(reading)
    types = [a["alert_type"] for a in alerts]
    assert "High current" in types
    assert "High power" in types  # 1704 > 1500 triggers high power as well


def test_evaluate_reading_high_power():
    """Power > 1500.0 W triggers High power warning alert."""
    reading = {"voltage": 124.0, "current": 13.0, "power": 1612.0, "frequency": 60.0}
    alerts = evaluate_reading_alerts(reading)
    types = [a["alert_type"] for a in alerts]
    assert "High power" in types


def test_evaluate_reading_abnormal_frequency():
    """Frequency < 59.7 Hz or > 60.3 Hz triggers Abnormal frequency alert."""
    # Under-frequency
    under = evaluate_reading_alerts({"voltage": 120.0, "current": 8.0, "power": 960.0, "frequency": 59.4})
    assert any(a["alert_type"] == "Abnormal frequency" for a in under)

    # Over-frequency
    over = evaluate_reading_alerts({"voltage": 120.0, "current": 8.0, "power": 960.0, "frequency": 60.6})
    assert any(a["alert_type"] == "Abnormal frequency" for a in over)


# ─── 3. Email Template & Simulation Disclaimer ───

def test_email_body_contains_required_fields_and_disclaimer():
    """Both HTML and plain templates must contain alert details and academic simulation disclaimer."""
    html = build_alert_email_html(
        alert_type="High voltage",
        severity="critical",
        measured_value=128.4,
        unit="V",
        threshold_display="> 125.0 V",
        location="Namakkal Town Feeder",
        timestamp="2026-11-09 16:30:00 UTC",
    )
    plain = build_alert_email_plain(
        alert_type="High voltage",
        severity="critical",
        measured_value=128.4,
        unit="V",
        threshold_display="> 125.0 V",
        location="Namakkal Town Feeder",
        timestamp="2026-11-09 16:30:00 UTC",
    )

    for body in (html, plain):
        assert "High voltage" in body
        assert "CRITICAL" in body
        assert "128.4" in body
        assert "Namakkal Town Feeder" in body
        assert "2026-11-09 16:30:00 UTC" in body
        # Requirement 7: Clearly state readings are simulated demonstration data, not actual utility measurements
        assert "simulated demonstration data" in body.lower()
        assert "actual utility measurements" in body.lower()


# ─── 4. Mocked SMTP Email Delivery ───

def test_send_alert_email_mocked_smtp_success():
    """Verify SMTP lifecycle is fully executed without sending real email."""
    mock_smtp_instance = mock.MagicMock()

    with mock.patch("smtplib.SMTP", return_value=mock_smtp_instance):
        result = send_alert_email(
            recipient_emails=["viewer1@example.com", "viewer2@example.com"],
            alert_type="High voltage",
            severity="critical",
            measured_value=128.0,
            unit="V",
            threshold_display="> 125.0 V",
            location="Namakkal",
            timestamp="2026-11-09T16:30:00",
            smtp_config={
                "server": "smtp.mock.local",
                "port": 587,
                "email": "alert@gridnetx.local",
                "password": "mockpassword",
                "use_tls": True,
            },
        )

        assert result["success"] is True
        assert result["recipients_count"] == 2
        assert result["error"] is None

        # Verify SMTP call flow
        mock_smtp_instance.starttls.assert_called_once()
        mock_smtp_instance.login.assert_called_once_with("alert@gridnetx.local", "mockpassword")
        assert mock_smtp_instance.sendmail.call_count == 2
        mock_smtp_instance.quit.assert_called_once()


def test_send_alert_email_handles_auth_error_safely():
    """Verify SMTPAuthenticationError is caught gracefully without credentials in return value."""
    mock_smtp_instance = mock.MagicMock()
    mock_smtp_instance.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Authentication failed")

    with mock.patch("smtplib.SMTP", return_value=mock_smtp_instance):
        result = send_alert_email(
            recipient_emails=["viewer@example.com"],
            alert_type="Low voltage",
            severity="critical",
            measured_value=108.0,
            unit="V",
            threshold_display="< 112.0 V",
            location="Salem",
            timestamp="2026-11-09T16:30:00",
            smtp_config={
                "server": "smtp.mock.local",
                "port": 587,
                "email": "alert@gridnetx.local",
                "password": "topsecretpassword",
                "use_tls": True,
            },
        )

        assert result["success"] is False
        assert "authentication failed" in result["error"].lower()
        # Ensure password is not leaked anywhere in result
        assert "topsecretpassword" not in str(result)


def test_send_alert_email_no_recipients_skips():
    """When recipient list is empty, SMTP connection should not even be attempted."""
    with mock.patch("smtplib.SMTP") as mock_smtp:
        result = send_alert_email(
            recipient_emails=[],
            alert_type="High voltage",
            severity="critical",
            measured_value=128.0,
            unit="V",
            threshold_display="> 125.0 V",
            location="Namakkal",
            timestamp="2026-11-09T16:30:00",
        )
        assert result["success"] is True
        assert result["recipients_count"] == 0
        mock_smtp.assert_not_called()


# ─── 5. Viewer Filtering & Deduplication ───

def test_notify_viewers_filters_roles_and_active(app, db_session):
    """
    Ensure only ACTIVE users with role 'viewer' and non-empty email receive notifications.
    Admins, operators, inactive viewers, and viewers with no email must be skipped.
    """
    from app import User

    # Set up accounts
    active_viewer_with_email = User(username="v_active", role="viewer", is_active=True, email="v_active@test.com")
    active_viewer_with_email.set_password("pass12345")

    inactive_viewer = User(username="v_disabled", role="viewer", is_active=False, email="v_disabled@test.com")
    inactive_viewer.set_password("pass12345")

    viewer_no_email = User(username="v_noemail", role="viewer", is_active=True, email=None)
    viewer_no_email.set_password("pass12345")

    active_operator = User(username="op_active", role="operator", is_active=True, email="op@test.com")
    active_operator.set_password("pass12345")

    active_admin = User(username="adm_active", role="admin", is_active=True, email="adm@test.com")
    active_admin.set_password("pass12345")

    db_session.add_all([active_viewer_with_email, inactive_viewer, viewer_no_email, active_operator, active_admin])
    db_session.commit()

    with mock.patch("email_notifications.send_alert_email") as mock_send:
        mock_send.return_value = {"success": True, "recipients_count": 1, "error": None}

        from app import Session
        result = notify_viewers_of_alert(
            alert_id=101,
            alert_type="High voltage",
            severity="critical",
            measured_value=129.0,
            unit="V",
            threshold_display="> 125.0 V",
            location="Namakkal",
            timestamp="2026-11-09T16:30:00",
            db_session_factory=Session,
            user_model=User,
        )

        assert result["success"] is True
        mock_send.assert_called_once()
        recipients_called = mock_send.call_args[1]["recipient_emails"]
        assert recipients_called == ["v_active@test.com"]


def test_notify_viewers_deduplication(app, db_session):
    """
    Ensure the same alert ID is emailed at most ONCE, even when called multiple times.
    (Requirement 5: Do not send repeated emails every time dashboard polls/refreshes).
    """
    from app import User, Session

    viewer = User(username="dedup_viewer", role="viewer", is_active=True, email="dedup@test.com")
    viewer.set_password("pass12345")
    db_session.add(viewer)
    db_session.commit()

    with mock.patch("email_notifications.send_alert_email") as mock_send:
        mock_send.return_value = {"success": True, "recipients_count": 1, "error": None}

        # First call: should send
        res1 = notify_viewers_of_alert(
            alert_id=5001,
            alert_type="High current",
            severity="critical",
            measured_value=13.5,
            unit="A",
            threshold_display="> 12.0 A",
            location="Namakkal",
            timestamp="2026-11-09T16:30:00",
            db_session_factory=Session,
            user_model=User,
        )
        assert res1["success"] is True
        assert mock_send.call_count == 1

        # Second call (simulating dashboard poll for the same alert): must be skipped
        res2 = notify_viewers_of_alert(
            alert_id=5001,
            alert_type="High current",
            severity="critical",
            measured_value=13.5,
            unit="A",
            threshold_display="> 12.0 A",
            location="Namakkal",
            timestamp="2026-11-09T16:30:00",
            db_session_factory=Session,
            user_model=User,
        )
        assert res2["skipped"] == "already_notified"
        # send_alert_email count must STILL be 1 (no duplicate sent)
        assert mock_send.call_count == 1


# ─── 6. User Management API Integration ───

def test_admin_can_update_user_email(admin_client, db_session):
    """Administrators must be able to update user emails."""
    from app import User

    viewer = User(username="updatable_viewer", role="viewer", is_active=True, email=None)
    viewer.set_password("pass12345")
    db_session.add(viewer)
    db_session.commit()

    res = admin_client.post(
        f"/api/users/{viewer.id}/update-email",
        json={"email": "new_email@example.com"}
    )
    assert res.status_code == 200
    data = res.get_json()
    assert data["status"] == "success"

    # Verify in DB
    db_session.expire_all()
    updated = db_session.query(User).filter_by(id=viewer.id).first()
    assert updated.email == "new_email@example.com"


def test_admin_update_user_email_invalid_format(admin_client, db_session):
    """Invalid email syntax returns 400 error."""
    from app import User

    viewer = User(username="syntax_viewer", role="viewer", is_active=True)
    viewer.set_password("pass12345")
    db_session.add(viewer)
    db_session.commit()

    res = admin_client.post(
        f"/api/users/{viewer.id}/update-email",
        json={"email": "not-an-email"}
    )
    assert res.status_code == 400
    data = res.get_json()
    assert "Invalid email address format" in data["message"]


def test_admin_can_register_user_with_email(admin_client, db_session):
    """Administrators can provision a new Viewer with an email address directly."""
    from app import User

    res = admin_client.post(
        "/api/users",
        json={
            "username": "brand_new_viewer",
            "password": "strongPassword123",
            "role": "viewer",
            "email": "newbie@gridnetx.local"
        }
    )
    assert res.status_code == 201
    data = res.get_json()
    assert data["status"] == "success"
    assert data["user"]["email"] == "newbie@gridnetx.local"

    # Check DB
    db_user = db_session.query(User).filter_by(username="brand_new_viewer").first()
    assert db_user is not None
    assert db_user.email == "newbie@gridnetx.local"


def test_non_admin_cannot_update_email(client, db_session):
    """Unauthorized / non-admin users must receive 401 or 403 when updating emails."""
    from app import User

    viewer = User(username="target_viewer", role="viewer", is_active=True)
    viewer.set_password("pass12345")
    db_session.add(viewer)
    db_session.commit()

    # Unauthenticated
    res = client.post(
        f"/api/users/{viewer.id}/update-email",
        json={"email": "hacker@evil.com"}
    )
    assert res.status_code == 401


# ─── 7. Reading Generation Triggers Email ───

def test_generate_simulated_reading_triggers_email(app, db_session):
    """
    When generate_simulated_reading generates an anomaly, notify_viewers_of_alert
    is called with alert parameters and reading location.
    """
    from app import generate_simulated_reading, User

    viewer = User(username="sim_viewer", role="viewer", is_active=True, email="sim@test.com")
    viewer.set_password("pass12345")
    db_session.add(viewer)
    db_session.commit()

    # Force random readings to trigger high voltage
    with mock.patch("random.uniform") as mock_rnd:
        # voltage=128.0, current=8.0, frequency=60.0, energy=1500.0
        mock_rnd.side_effect = [128.0, 8.0, 60.0, 1500.0]

        with mock.patch("email_notifications.send_alert_email") as mock_send:
            mock_send.return_value = {"success": True, "recipients_count": 1, "error": None}

            reading_dict, alert_msgs = generate_simulated_reading()

            assert "High voltage" in alert_msgs
            assert reading_dict["voltage"] == 128.0
            mock_send.assert_called()
            call_kwargs = mock_send.call_args[1]
            assert call_kwargs["alert_type"] == "High voltage"
            assert call_kwargs["severity"] == "critical"
            assert call_kwargs["recipient_emails"] == ["sim@test.com"]
