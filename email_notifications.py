"""
GridNetX Email Notification Service
-------------------------------------
Sends email alerts to active Viewer accounts when critical grid anomalies are
detected (high voltage, low voltage, high current, high power, abnormal frequency).

DESIGN PRINCIPLES:
- Credentials are loaded exclusively from environment variables via python-dotenv.
  They are never hardcoded, logged, or included in error messages.
- Each unique alert is emailed at most once. A lightweight in-memory set tracks
  already-notified alert IDs to prevent duplicate sends during dashboard polling.
- All electrical readings are clearly labelled as simulated demonstration data.
- Email delivery attempts and failures are logged without exposing credentials.
"""

import datetime
import logging
import os
import smtplib
import threading
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger("GridNetXEmail")

# ─── Alert Thresholds (match generate_simulated_reading in app.py) ───
# These mirror the existing alert logic in the codebase and extend it to cover
# all five critical anomaly categories requested.
ALERT_THRESHOLDS = {
    "High voltage":      {"metric": "voltage",   "comparator": "gt", "threshold": 125.0,  "unit": "V",  "severity": "critical"},
    "Low voltage":       {"metric": "voltage",   "comparator": "lt", "threshold": 112.0,  "unit": "V",  "severity": "critical"},
    "High current":      {"metric": "current",   "comparator": "gt", "threshold": 12.0,   "unit": "A",  "severity": "critical"},
    "High power":        {"metric": "power",     "comparator": "gt", "threshold": 1500.0, "unit": "W",  "severity": "warning"},
    "Abnormal frequency": {"metric": "frequency", "comparator": "out", "threshold_low": 59.7, "threshold_high": 60.3, "unit": "Hz", "severity": "warning"},
}

# ─── Deduplication ───
_notified_alert_ids: Set[int] = set()
_notified_lock = threading.Lock()

# Expose max size so the set doesn't grow unbounded in long-running processes
_MAX_TRACKED_IDS = 50_000


def _is_already_notified(alert_id: int) -> bool:
    """Return True if this alert ID has already triggered an email."""
    with _notified_lock:
        return alert_id in _notified_alert_ids


def _mark_notified(alert_id: int) -> None:
    """Record that an email was sent for this alert ID."""
    with _notified_lock:
        if len(_notified_alert_ids) >= _MAX_TRACKED_IDS:
            # Evict oldest half (approximate LRU via set reset)
            _notified_alert_ids.clear()
            logger.info("Notification deduplication cache cleared (reached %d entries).", _MAX_TRACKED_IDS)
        _notified_alert_ids.add(alert_id)


def clear_notified_cache() -> None:
    """Reset the deduplication cache (useful in testing)."""
    with _notified_lock:
        _notified_alert_ids.clear()


def get_smtp_config() -> Dict[str, Any]:
    """
    Read SMTP settings from environment variables.
    Returns a dict with keys: server, port, email, password, use_tls.
    Raises ValueError if required settings are missing.
    """
    server = os.environ.get("SMTP_SERVER", "").strip()
    port_str = os.environ.get("SMTP_PORT", "587").strip()
    email = os.environ.get("SMTP_EMAIL", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "")
    use_tls = os.environ.get("SMTP_USE_TLS", "True").strip().lower() in ("true", "1", "yes")

    if not server or not email or not password:
        raise ValueError(
            "Incomplete SMTP configuration. Ensure SMTP_SERVER, SMTP_EMAIL, and "
            "SMTP_PASSWORD are set in your .env file."
        )

    try:
        port = int(port_str)
    except ValueError:
        raise ValueError(f"SMTP_PORT must be an integer, got '{port_str}'.")

    return {
        "server": server,
        "port": port,
        "email": email,
        "password": password,
        "use_tls": use_tls,
    }


def evaluate_reading_alerts(reading: Dict[str, float]) -> List[Dict[str, Any]]:
    """
    Evaluate a sensor reading dict against ALERT_THRESHOLDS.
    Returns a list of triggered alert descriptors (may be empty).
    """
    triggered = []
    for alert_name, spec in ALERT_THRESHOLDS.items():
        metric = spec["metric"]
        value = reading.get(metric)
        if value is None:
            continue

        fired = False
        threshold_display = ""

        if spec["comparator"] == "gt":
            if value > spec["threshold"]:
                fired = True
                threshold_display = f"> {spec['threshold']} {spec['unit']}"
        elif spec["comparator"] == "lt":
            if value < spec["threshold"]:
                fired = True
                threshold_display = f"< {spec['threshold']} {spec['unit']}"
        elif spec["comparator"] == "out":
            low = spec["threshold_low"]
            high = spec["threshold_high"]
            if value < low or value > high:
                fired = True
                threshold_display = f"outside {low}–{high} {spec['unit']}"

        if fired:
            triggered.append({
                "alert_type": alert_name,
                "severity": spec["severity"],
                "metric": metric,
                "measured_value": value,
                "unit": spec["unit"],
                "threshold_display": threshold_display,
            })

    return triggered


def build_alert_email_html(
    alert_type: str,
    severity: str,
    measured_value: float,
    unit: str,
    threshold_display: str,
    location: str,
    timestamp: str,
) -> str:
    """Build a clean HTML email body for a single alert."""
    severity_color = "#C43D3D" if severity == "critical" else "#C88719"
    severity_label = severity.upper()

    return f"""\
<html>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; color: #1E293B; max-width: 600px; margin: 0 auto; padding: 20px;">
  <div style="background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 8px; padding: 24px;">
    <h2 style="margin: 0 0 4px 0; color: #0F172A;">
      GridNetX Alert Notification
    </h2>
    <p style="margin: 0 0 20px 0; font-size: 0.85rem; color: #64748B;">
      Smart Grid Monitoring System
    </p>

    <div style="background: #FFFFFF; border: 1px solid #E2E8F0; border-left: 4px solid {severity_color}; border-radius: 6px; padding: 16px; margin-bottom: 16px;">
      <table style="width: 100%; border-collapse: collapse; font-size: 0.92rem;">
        <tr>
          <td style="padding: 6px 12px; font-weight: 600; color: #475569; width: 140px;">Alert Type</td>
          <td style="padding: 6px 12px; color: #0F172A;">{alert_type}</td>
        </tr>
        <tr>
          <td style="padding: 6px 12px; font-weight: 600; color: #475569;">Severity</td>
          <td style="padding: 6px 12px;">
            <span style="background: {severity_color}; color: #FFF; padding: 2px 8px; border-radius: 4px; font-size: 0.78rem; font-weight: 700;">
              {severity_label}
            </span>
          </td>
        </tr>
        <tr>
          <td style="padding: 6px 12px; font-weight: 600; color: #475569;">Measured Value</td>
          <td style="padding: 6px 12px; color: #0F172A;">{measured_value} {unit}</td>
        </tr>
        <tr>
          <td style="padding: 6px 12px; font-weight: 600; color: #475569;">Threshold</td>
          <td style="padding: 6px 12px; color: #0F172A;">{threshold_display}</td>
        </tr>
        <tr>
          <td style="padding: 6px 12px; font-weight: 600; color: #475569;">Location</td>
          <td style="padding: 6px 12px; color: #0F172A;">{location}</td>
        </tr>
        <tr>
          <td style="padding: 6px 12px; font-weight: 600; color: #475569;">Timestamp</td>
          <td style="padding: 6px 12px; color: #0F172A;">{timestamp}</td>
        </tr>
      </table>
    </div>

    <div style="background: #FFFBEB; border: 1px solid #FDE68A; border-radius: 6px; padding: 12px 16px; font-size: 0.82rem; color: #92400E;">
      <strong>Disclaimer:</strong> All electrical readings in GridNetX are
      <strong>simulated demonstration data</strong> generated for academic and
      training purposes. They do not represent actual utility measurements or
      real-world electrical grid conditions.
    </div>

    <p style="margin-top: 20px; font-size: 0.78rem; color: #94A3B8; text-align: center;">
      This is an automated notification from GridNetX Smart Grid Monitoring.
      Please do not reply to this email.
    </p>
  </div>
</body>
</html>"""


def build_alert_email_plain(
    alert_type: str,
    severity: str,
    measured_value: float,
    unit: str,
    threshold_display: str,
    location: str,
    timestamp: str,
) -> str:
    """Build a plain-text fallback for the alert email."""
    return (
        f"GridNetX Alert Notification\n"
        f"{'=' * 40}\n\n"
        f"Alert Type:      {alert_type}\n"
        f"Severity:        {severity.upper()}\n"
        f"Measured Value:  {measured_value} {unit}\n"
        f"Threshold:       {threshold_display}\n"
        f"Location:        {location}\n"
        f"Timestamp:       {timestamp}\n\n"
        f"DISCLAIMER: All electrical readings in GridNetX are simulated demonstration data\n"
        f"generated for academic and training purposes. They do not represent\n"
        f"actual utility measurements or real-world electrical grid conditions.\n\n"
        f"This is an automated notification from GridNetX Smart Grid Monitoring.\n"
    )


def send_alert_email(
    recipient_emails: List[str],
    alert_type: str,
    severity: str,
    measured_value: float,
    unit: str,
    threshold_display: str,
    location: str,
    timestamp: str,
    smtp_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Send an alert notification email to a list of recipients.

    Returns a dict with 'success' (bool), 'recipients_count', and 'error' (if any).
    Credentials are never included in log messages or return values.
    """
    if not recipient_emails:
        logger.info("No recipient emails provided; skipping alert email.")
        return {"success": True, "recipients_count": 0, "error": None, "skipped": "no_recipients"}

    try:
        cfg = smtp_config or get_smtp_config()
    except ValueError as e:
        logger.error("SMTP configuration error: %s", str(e))
        return {"success": False, "recipients_count": 0, "error": str(e)}

    html_body = build_alert_email_html(
        alert_type=alert_type,
        severity=severity,
        measured_value=measured_value,
        unit=unit,
        threshold_display=threshold_display,
        location=location,
        timestamp=timestamp,
    )
    plain_body = build_alert_email_plain(
        alert_type=alert_type,
        severity=severity,
        measured_value=measured_value,
        unit=unit,
        threshold_display=threshold_display,
        location=location,
        timestamp=timestamp,
    )

    subject = f"[GridNetX {severity.upper()}] {alert_type} — {location}"

    try:
        if cfg["use_tls"]:
            server = smtplib.SMTP(cfg["server"], cfg["port"], timeout=15)
            server.ehlo()
            server.starttls()
            server.ehlo()
        else:
            server = smtplib.SMTP(cfg["server"], cfg["port"], timeout=15)
            server.ehlo()

        server.login(cfg["email"], cfg["password"])

        for recipient in recipient_emails:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"] = f"GridNetX Alerts <{cfg['email']}>"
            msg["To"] = recipient

            msg.attach(MIMEText(plain_body, "plain", "utf-8"))
            msg.attach(MIMEText(html_body, "html", "utf-8"))

            server.sendmail(cfg["email"], recipient, msg.as_string())

        server.quit()

        logger.info(
            "Alert email sent successfully: type=%s, severity=%s, recipients=%d",
            alert_type, severity, len(recipient_emails),
        )
        return {"success": True, "recipients_count": len(recipient_emails), "error": None}

    except smtplib.SMTPAuthenticationError:
        logger.error("SMTP authentication failed. Verify SMTP_EMAIL and SMTP_PASSWORD in .env (credentials not logged).")
        return {"success": False, "recipients_count": 0, "error": "SMTP authentication failed. Check credentials in .env file."}
    except smtplib.SMTPException as e:
        logger.error("SMTP error sending alert email: %s", type(e).__name__)
        return {"success": False, "recipients_count": 0, "error": f"SMTP error: {type(e).__name__}"}
    except OSError as e:
        logger.error("Network error sending alert email: %s", str(e))
        return {"success": False, "recipients_count": 0, "error": f"Network error: {str(e)}"}


def notify_viewers_of_alert(
    alert_id: int,
    alert_type: str,
    severity: str,
    measured_value: float,
    unit: str,
    threshold_display: str,
    location: str,
    timestamp: str,
    db_session_factory,
    user_model,
    smtp_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    High-level function: send email for a NEW alert to all active Viewers with
    registered emails. Skips silently if the alert was already notified.

    Parameters:
        alert_id:            Database ID of the alert (for deduplication)
        alert_type:          e.g. "High voltage"
        severity:            e.g. "critical"
        measured_value:      The reading that triggered the alert
        unit:                Measurement unit
        threshold_display:   Human-readable threshold string
        location:            Place / area name
        timestamp:           ISO timestamp string
        db_session_factory:  SQLAlchemy sessionmaker
        user_model:          The User ORM class
        smtp_config:         Optional override for testing
    """
    if _is_already_notified(alert_id):
        logger.debug("Alert %d already notified; skipping.", alert_id)
        return {"success": True, "skipped": "already_notified", "recipients_count": 0}

    # Query active viewers with a registered email
    db = db_session_factory()
    try:
        viewers = (
            db.query(user_model)
            .filter_by(role="viewer", is_active=True)
            .filter(user_model.email.isnot(None))
            .filter(user_model.email != "")
            .all()
        )
        recipient_emails = [v.email for v in viewers if v.email and v.email.strip()]
    finally:
        db.close()

    if not recipient_emails:
        logger.info("No active viewers with email addresses; skipping notification for alert %d.", alert_id)
        _mark_notified(alert_id)
        return {"success": True, "skipped": "no_recipients", "recipients_count": 0}

    result = send_alert_email(
        recipient_emails=recipient_emails,
        alert_type=alert_type,
        severity=severity,
        measured_value=measured_value,
        unit=unit,
        threshold_display=threshold_display,
        location=location,
        timestamp=timestamp,
        smtp_config=smtp_config,
    )

    if result["success"]:
        _mark_notified(alert_id)

    return result

