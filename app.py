from flask import Flask, render_template, jsonify, request, send_file, session, redirect, url_for, g, flash, abort
import random
import datetime
import io
import csv
import logging
import math
import os
import json
import secrets
import functools
import threading
import time
import click
import numpy as np
import joblib
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import create_engine, Column, Integer, Float, String, Boolean, DateTime
from sqlalchemy.orm import declarative_base, sessionmaker
from chatbot import process_chat_message
from location_demand import geocode_location, generate_location_demand_profile, CONFIGURED_PLACES, get_place_telemetry
from email_notifications import (
    ALERT_THRESHOLDS,
    evaluate_reading_alerts,
    notify_viewers_of_alert,
    clear_notified_cache,
)

# Load environment variables from .env file (never overrides existing env vars)
load_dotenv()

# Initialize Flask app
app = Flask(__name__)

# Security & Session Configuration
_env_secret = os.environ.get('GRIDNETX_SECRET_KEY')
if not _env_secret:
    # Do not silently fall back to a hardcoded secret.
    # Generate an ephemeral cryptographic random secret and issue an explicit warning.
    _env_secret = secrets.token_hex(32)
    import warnings
    warnings.warn(
        "GRIDNETX_SECRET_KEY environment variable is not set. An ephemeral cryptographic random key has been generated for this process. "
        "Sessions will not survive server restarts. For persistent sessions, set $env:GRIDNETX_SECRET_KEY in PowerShell.",
        RuntimeWarning
    )

app.config['SECRET_KEY'] = _env_secret
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
# Allow HTTPS-only cookies in production via environment flag
app.config['SESSION_COOKIE_SECURE'] = os.environ.get('GRIDNETX_SECURE_COOKIE', 'false').lower() in ('true', '1')
app.config['PERMANENT_SESSION_LIFETIME'] = datetime.timedelta(hours=8)

# Set up SQLite database using SQLAlchemy (configurable via GRIDNETX_DATABASE_URI)
DB_URI = os.environ.get('GRIDNETX_DATABASE_URI', 'sqlite:///gridnetx.db')
engine = create_engine(DB_URI, echo=False)
Base = declarative_base()

class SensorReading(Base):
    __tablename__ = 'sensor_readings'
    id = Column(Integer, primary_key=True)
    timestamp = Column(DateTime, default=datetime.datetime.utcnow)
    voltage = Column(Float)
    current = Column(Float)
    power = Column(Float)
    frequency = Column(Float)
    energy = Column(Float)
    simulated = Column(Boolean, default=True)
    place = Column(String(100), default='Namakkal')
    area = Column(String(100), default='Town Feeder')

class Alert(Base):
    __tablename__ = 'alerts'
    id = Column(Integer, primary_key=True)
    timestamp = Column(DateTime, default=datetime.datetime.utcnow)
    message = Column(String)
    acknowledged = Column(Boolean, default=False)
    place = Column(String(100), default='Namakkal')
    area = Column(String(100), default='Town Feeder')
    severity = Column(String(20), default='warning')
    reason = Column(String(255), default='Threshold anomaly')

class User(Base):
    __tablename__ = 'users'
    id = Column(Integer, primary_key=True)
    username = Column(String(50), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), nullable=False, default='viewer')  # 'admin', 'operator', 'viewer'
    is_active = Column(Boolean, default=True, nullable=False)
    email = Column(String(255), nullable=True, default=None)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def to_dict(self):
        return {
            'id': self.id,
            'username': self.username,
            'role': self.role,
            'is_active': self.is_active,
            'email': self.email or '',
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }

Base.metadata.create_all(engine)
Session = sessionmaker(bind=engine)

# ─── Migrate existing databases: add 'email' column if missing ───
try:
    with engine.connect() as _conn:
        from sqlalchemy import text as _sa_text, inspect as _sa_inspect
        _inspector = _sa_inspect(engine)
        _user_columns = [c['name'] for c in _inspector.get_columns('users')]
        if 'email' not in _user_columns:
            _conn.execute(_sa_text("ALTER TABLE users ADD COLUMN email VARCHAR(255)"))
            _conn.commit()
            logging.getLogger("GridNetXEmail").info("Migrated 'users' table: added 'email' column.")
except Exception:
    pass  # Table may not exist yet on first run; create_all already handles it

# ─── Email Notification Logger ───
_email_logger = logging.getLogger("GridNetXEmail")
if not _email_logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s [%(name)s] %(levelname)s: %(message)s"))
    _email_logger.addHandler(_handler)
    _email_logger.setLevel(logging.INFO)

# ─── CSRF & Context Helpers ───
def get_csrf_token():
    if '_csrf_token' not in session:
        session['_csrf_token'] = secrets.token_hex(32)
    return session['_csrf_token']

@app.context_processor
def inject_globals():
    return {
        'csrf_token': get_csrf_token,
        'current_user': getattr(g, 'current_user', None),
    }

# In-memory brute force protection tracking
_failed_login_attempts = {}

def check_rate_limit(username):
    now = time.time()
    info = _failed_login_attempts.get(username)
    if not info:
        return False, 0
    if info['lockout_until'] > now:
        return True, int(info['lockout_until'] - now)
    if info['lockout_until'] != 0 and info['lockout_until'] <= now:
        _failed_login_attempts[username] = {'count': 0, 'lockout_until': 0}
    return False, 0

def record_failed_attempt(username):
    now = time.time()
    info = _failed_login_attempts.setdefault(username, {'count': 0, 'lockout_until': 0})
    info['count'] += 1
    if info['count'] >= 5:
        info['lockout_until'] = now + 300  # 5 minutes lockout

def reset_failed_attempts(username):
    if username in _failed_login_attempts:
        del _failed_login_attempts[username]

# In-memory registration rate limiting (max 5 registration submissions per 10 minutes per client)
_registration_attempts = {}

def check_registration_rate_limit(client_id):
    if app.config.get('TESTING_RATE_LIMIT_DISABLED'):
        return False, 0
    now = time.time()
    history = _registration_attempts.get(client_id, [])
    history = [t for t in history if now - t < 600]
    _registration_attempts[client_id] = history
    if len(history) >= 5:
        oldest = history[0]
        wait_secs = int(600 - (now - oldest))
        return True, max(1, wait_secs)
    return False, 0

def record_registration_attempt(client_id):
    now = time.time()
    history = _registration_attempts.setdefault(client_id, [])
    history.append(now)

@app.before_request
def load_user_and_check_csrf():
    # 1. Load active user
    user_id = session.get('user_id')
    if user_id is None:
        g.current_user = None
    else:
        db = Session()
        user = db.query(User).filter_by(id=user_id).first()
        db.close()
        if user is None or not user.is_active:
            session.clear()
            g.current_user = None
        else:
            g.current_user = user

    # 2. Check CSRF on state-changing requests
    if request.method in ('POST', 'PUT', 'DELETE', 'PATCH'):
        if app.config.get('TESTING_CSRF_DISABLED'):
            return

        token = None
        if request.form and 'csrf_token' in request.form:
            token = request.form.get('csrf_token')
        elif request.is_json and isinstance(request.json, dict) and 'csrf_token' in request.json:
            token = request.json.get('csrf_token')

        if not token:
            token = request.headers.get('X-CSRFToken') or request.headers.get('X-CSRF-Token')

        expected = session.get('_csrf_token')
        if not token or not expected or not secrets.compare_digest(str(token), str(expected)):
            if request.path.startswith('/api/') or request.is_json:
                return jsonify({'status': 'error', 'error': 'CSRF token missing or invalid.', 'message': 'CSRF token missing or invalid.'}), 400
            template = 'register.html' if request.path == '/register' else 'login.html'
            return render_template(template, error='Security validation failed (invalid CSRF token). Please try again.'), 400

# ─── Role-Based Access Control Decorators ───
def login_required(f):
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        if g.current_user is None:
            if request.path.startswith('/api/') or request.is_json:
                return jsonify({'status': 'error', 'error': 'Authentication required. Please log in.', 'message': 'Authentication required. Please log in.'}), 401
            return redirect(url_for('login', next=request.path))
        return f(*args, **kwargs)
    return decorated

def roles_required(*allowed_roles):
    def decorator(f):
        @functools.wraps(f)
        def decorated(*args, **kwargs):
            if g.current_user is None:
                if request.path.startswith('/api/') or request.is_json:
                    return jsonify({'status': 'error', 'error': 'Authentication required. Please log in.', 'message': 'Authentication required. Please log in.'}), 401
                return redirect(url_for('login', next=request.path))
            if g.current_user.role not in allowed_roles:
                if request.path.startswith('/api/') or request.is_json:
                    return jsonify({
                        'status': 'error',
                        'error': f"Access forbidden: insufficient permissions. Role '{g.current_user.role}' lacks permission for this action.",
                        'message': f"Access forbidden: insufficient permissions. Role '{g.current_user.role}' lacks permission for this action."
                    }), 403
                return render_template('unauthorized.html', required_roles=allowed_roles, user_role=g.current_user.role), 403
            return f(*args, **kwargs)
        return decorated
    return decorator

# ─── Telemetry & Data Helpers ───
def generate_simulated_reading():
    """Generate a simulated sensor reading, persist it, check thresholds, and send email alerts for new critical events."""
    voltage = round(random.uniform(110, 130), 2)
    current = round(random.uniform(5, 15), 2)
    power = round(voltage * current, 2)
    frequency = round(random.uniform(59.5, 60.5), 2)
    energy = round(random.uniform(1000, 2000), 2)  # kWh
    reading = SensorReading(
        voltage=voltage,
        current=current,
        power=power,
        frequency=frequency,
        energy=energy,
        simulated=True,
    )
    session_db = Session()
    session_db.add(reading)

    # ─── Extended Alert Detection (all 5 categories) ───
    reading_dict_for_check = {
        'voltage': voltage,
        'current': current,
        'power': power,
        'frequency': frequency,
    }
    triggered = evaluate_reading_alerts(reading_dict_for_check)
    alert_msgs = []
    new_alert_records = []

    for t in triggered:
        alert_msgs.append(t['alert_type'])
        alert_record = Alert(
            message=t['alert_type'],
            acknowledged=False,
            severity=t['severity'],
            reason=f"Measured {t['measured_value']} {t['unit']} ({t['threshold_display']})",
        )
        session_db.add(alert_record)
        new_alert_records.append((alert_record, t))

    session_db.commit()

    # ─── Email Notifications (non-blocking, in background thread) ───
    timestamp_str = reading.timestamp.isoformat() if reading.timestamp else datetime.datetime.utcnow().isoformat()
    for alert_record, t in new_alert_records:
        _send_alert_email_background(
            alert_id=alert_record.id,
            alert_type=t['alert_type'],
            severity=t['severity'],
            measured_value=t['measured_value'],
            unit=t['unit'],
            threshold_display=t['threshold_display'],
            location=reading.place or 'Namakkal',
            timestamp=timestamp_str,
        )

    reading_dict = {
        'timestamp': timestamp_str,
        'voltage': reading.voltage,
        'current': reading.current,
        'power': reading.power,
        'frequency': reading.frequency,
        'energy': reading.energy,
        'simulated': reading.simulated,
    }
    session_db.close()
    return reading_dict, alert_msgs


def _send_alert_email_background(alert_id, alert_type, severity, measured_value, unit, threshold_display, location, timestamp):
    """Dispatch email notification in a background thread to avoid blocking the request."""
    def _worker():
        try:
            result = notify_viewers_of_alert(
                alert_id=alert_id,
                alert_type=alert_type,
                severity=severity,
                measured_value=measured_value,
                unit=unit,
                threshold_display=threshold_display,
                location=location,
                timestamp=timestamp,
                db_session_factory=Session,
                user_model=User,
            )
            if result.get('error'):
                app.logger.warning("Email notification for alert %d failed: %s", alert_id, result['error'])
        except Exception:
            app.logger.exception("Unexpected error in email notification worker for alert %d.", alert_id)

    if app.config.get('TESTING'):
        _worker()
        return None

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    return thread

def get_latest_readings(limit=20):
    session_db = Session()
    readings = session_db.query(SensorReading).order_by(SensorReading.timestamp.desc()).limit(limit).all()
    session_db.close()
    return readings

def get_all_alerts():
    session_db = Session()
    alerts = session_db.query(Alert).order_by(Alert.timestamp.desc()).all()
    session_db.close()
    return alerts

# ─── Public Pages ───
@app.route('/')
def home():
    return render_template('index.html')

@app.route('/about')
def about():
    return render_template('about.html')

# ─── Authentication Routes ───
@app.route('/login', methods=['GET', 'POST'])
def login():
    if g.current_user is not None:
        return redirect(url_for('dashboard'))

    next_url = request.args.get('next') or request.form.get('next')
    if next_url and not next_url.startswith('/'):
        next_url = None

    if request.method == 'POST':
        username = (request.form.get('username') or '').strip().lower()
        password = request.form.get('password') or ''

        if not username or not password:
            return render_template('login.html', error="Username and password are required.", next_url=next_url), 400

        is_limited, wait_secs = check_rate_limit(username)
        if is_limited:
            return render_template('login.html', error=f"Too many failed login attempts. Please wait {wait_secs} seconds before trying again.", next_url=next_url), 429

        db = Session()
        user = db.query(User).filter_by(username=username).first()
        db.close()

        if user is None or not user.check_password(password):
            record_failed_attempt(username)
            return render_template('login.html', error="Invalid username or password.", next_url=next_url), 401

        if not user.is_active:
            return render_template('login.html', error="Account is disabled. Please contact an administrator.", next_url=next_url), 401

        reset_failed_attempts(username)
        session.clear()
        session['user_id'] = user.id
        session['username'] = user.username
        session['role'] = user.role
        session['_csrf_token'] = secrets.token_hex(32)
        session.permanent = True

        target = next_url if (next_url and next_url != '/login') else url_for('dashboard')
        return redirect(target)

    return render_template('login.html', next_url=next_url)

@app.route('/register', methods=['GET', 'POST'])
def register():
    if g.current_user is not None:
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        client_ip = request.headers.get('X-Forwarded-For', request.remote_addr or 'unknown').split(',')[0].strip()
        is_limited, wait_secs = check_registration_rate_limit(client_ip)
        if is_limited:
            return render_template(
                'register.html',
                error=f"Too many registration attempts. Please wait {wait_secs} seconds before trying again."
            ), 429

        username = (request.form.get('username') or '').strip().lower()
        email = (request.form.get('email') or '').strip().lower()
        password = request.form.get('password') or ''
        confirm_password = request.form.get('confirm_password') or ''

        # 1. Required fields
        if not username or not email or not password or not confirm_password:
            return render_template('register.html', error="All fields are required.", username=username, email=email), 400

        # 2. Username format and length
        if len(username) < 3 or len(username) > 50:
            return render_template('register.html', error="Username must be between 3 and 50 characters long.", username=username, email=email), 400

        if not username.replace('_', '').isalnum():
            return render_template('register.html', error="Username may only contain letters, numbers, and underscores.", username=username, email=email), 400

        # 3. Email format validation
        import re as _re
        if not _re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
            return render_template('register.html', error="Please enter a valid email address.", username=username, email=email), 400

        # 4. Password length
        if len(password) < 8:
            return render_template('register.html', error="Password must be at least 8 characters long.", username=username, email=email), 400

        # 5. Password confirmation
        if password != confirm_password:
            return render_template('register.html', error="Passwords do not match. Please verify and re-enter.", username=username, email=email), 400

        # 6. Check duplicate username and duplicate email
        db = Session()
        existing_username = db.query(User).filter_by(username=username).first()
        if existing_username:
            db.close()
            return render_template('register.html', error=f"Username '{username}' is already taken. Please choose another.", username=username, email=email), 400

        existing_email = db.query(User).filter(User.email.isnot(None), User.email.ilike(email)).first()
        if existing_email:
            db.close()
            return render_template('register.html', error=f"Email '{email}' is already registered. Please sign in or use another email.", username=username, email=email), 400

        # 7. Role Security: Every self-registered account strictly receives 'viewer' role
        # and is activated immediately (is_active=True). Role parameter tampering is ignored.
        new_user = User(
            username=username,
            email=email,
            role='viewer',
            is_active=True
        )
        new_user.set_password(password)
        db.add(new_user)
        db.commit()
        db.close()

        record_registration_attempt(client_ip)
        flash("Account created successfully! Please sign in with your credentials.", "success")
        return redirect(url_for('login'))

    return render_template('register.html')

@app.route('/logout', methods=['GET', 'POST'])
def logout():
    if request.method == 'GET':
        # Protect against Logout CSRF via <img> tags or cross-origin GET links.
        # Direct GET requests redirect safely without invalidating the active session.
        if g.current_user:
            return redirect(url_for('dashboard'))
        return redirect(url_for('login'))
    session.clear()
    return redirect(url_for('login'))

# ─── Protected Engineering Pages ───
@app.route('/dashboard')
@login_required
def dashboard():
    return render_template('dashboard.html')

@app.route('/monitor')
@login_required
def monitor():
    return render_template('monitor.html')

@app.route('/prediction')
@login_required
def prediction():
    return redirect(url_for('monitor'))

@app.route('/alerts')
@login_required
def alerts_page():
    return render_template('alerts.html')

@app.route('/reports')
@login_required
def reports():
    return render_template('reports.html')

# ─── Administration User Management Pages & APIs ───
@app.route('/users')
@roles_required('admin')
def users_page():
    db = Session()
    all_users = db.query(User).order_by(User.id.asc()).all()
    db.close()
    return render_template('users.html', users=all_users)

@app.route('/api/users', methods=['GET', 'POST'])
@roles_required('admin')
def api_users():
    db = Session()
    if request.method == 'POST':
        data = request.get_json() or {}
        username = (data.get('username') or '').strip().lower()
        password = data.get('password') or ''
        role = (data.get('role') or 'viewer').strip().lower()
        email = (data.get('email') or '').strip()

        if len(username) < 3 or not username.replace('_', '').isalnum():
            db.close()
            return jsonify({'status': 'error', 'message': 'Username must be at least 3 characters and alphanumeric/underscore.'}), 400

        if len(password) < 8:
            db.close()
            return jsonify({'status': 'error', 'message': 'Password must be at least 8 characters long.'}), 400

        if role not in ('admin', 'operator', 'viewer'):
            db.close()
            return jsonify({'status': 'error', 'message': "Role must be 'admin', 'operator', or 'viewer'."}), 400

        if email:
            import re as _re
            if not _re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
                db.close()
                return jsonify({'status': 'error', 'message': 'Invalid email address format.'}), 400

        existing = db.query(User).filter_by(username=username).first()
        if existing:
            db.close()
            return jsonify({'status': 'error', 'message': f"Username '{username}' already exists."}), 400

        new_user = User(
            username=username,
            role=role,
            is_active=True,
            email=email if email else None
        )
        new_user.set_password(password)
        db.add(new_user)
        db.commit()
        res = new_user.to_dict()
        db.close()
        return jsonify({'status': 'success', 'user': res}), 201

    all_users = db.query(User).order_by(User.id.asc()).all()
    user_dicts = [u.to_dict() for u in all_users]
    db.close()
    return jsonify({'status': 'success', 'users': user_dicts})

@app.route('/api/users/<int:target_user_id>/toggle-status', methods=['POST'])
@roles_required('admin')
def api_toggle_user_status(target_user_id):
    if target_user_id == g.current_user.id:
        return jsonify({'status': 'error', 'error': 'Administrators cannot disable their own active account.', 'message': 'Administrators cannot disable their own active account.'}), 400

    db = Session()
    user = db.query(User).filter_by(id=target_user_id).first()
    if not user:
        db.close()
        return jsonify({'status': 'error', 'error': 'User not found.', 'message': 'User not found.'}), 404

    # Prevent disabling the last active administrator
    if user.role == 'admin' and user.is_active:
        active_admins = db.query(User).filter_by(role='admin', is_active=True).count()
        if active_admins <= 1:
            db.close()
            return jsonify({
                'status': 'error',
                'error': 'Cannot disable the last active administrator account.',
                'message': 'Cannot disable the last active administrator account.'
            }), 400

    user.is_active = not user.is_active
    db.commit()
    new_status = user.is_active
    db.close()
    return jsonify({'status': 'success', 'is_active': new_status})

@app.route('/api/users/<int:target_user_id>/reset-password', methods=['POST'])
@roles_required('admin')
def api_reset_user_password(target_user_id):
    data = request.get_json() or {}
    new_password = data.get('new_password') or ''
    if len(new_password) < 8:
        return jsonify({'status': 'error', 'message': 'New password must be at least 8 characters long.'}), 400

    db = Session()
    user = db.query(User).filter_by(id=target_user_id).first()
    if not user:
        db.close()
        return jsonify({'status': 'error', 'message': 'User not found.'}), 404

    user.set_password(new_password)
    db.commit()
    target_username = user.username
    db.close()
    return jsonify({'status': 'success', 'message': f"Password for '{target_username}' updated successfully."})

@app.route('/api/users/<int:target_user_id>/update-email', methods=['POST'])
@roles_required('admin')
def api_update_user_email(target_user_id):
    """Allow administrators to set or update the email address for any user account."""
    import re as _re
    data = request.get_json() or {}
    new_email = (data.get('email') or '').strip()

    # Allow clearing the email (set to empty)
    if new_email and not _re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', new_email):
        return jsonify({'status': 'error', 'message': 'Invalid email address format.'}), 400

    db = Session()
    user = db.query(User).filter_by(id=target_user_id).first()
    if not user:
        db.close()
        return jsonify({'status': 'error', 'message': 'User not found.'}), 404

    user.email = new_email if new_email else None
    db.commit()
    target_username = user.username
    db.close()
    return jsonify({'status': 'success', 'message': f"Email for '{target_username}' updated successfully."})

# ─── Protected API Endpoints ───
@app.route('/api/data')
@login_required
def api_data():
    """Return a set of simulated grid metrics and recent alerts."""
    reading_dict, new_alerts = generate_simulated_reading()
    return jsonify({
        'timestamp': reading_dict['timestamp'],
        'voltage': reading_dict['voltage'],
        'current': reading_dict['current'],
        'power': reading_dict['power'],
        'frequency': reading_dict['frequency'],
        'energy': reading_dict['energy'],
        'simulated': True,
        'new_alerts': new_alerts,
    })

@app.route('/api/readings')
@login_required
def api_readings():
    """Return recent sensor readings for charting."""
    readings = get_latest_readings()
    data = [
        {
            'timestamp': r.timestamp.isoformat(),
            'voltage': r.voltage,
            'current': r.current,
            'power': r.power,
            'frequency': r.frequency,
            'energy': r.energy,
        }
        for r in readings
    ]
    return jsonify(data)

@app.route('/api/alerts')
@login_required
def api_alerts():
    alerts = get_all_alerts()
    data = [
        {
            'id': a.id,
            'timestamp': a.timestamp.isoformat(),
            'message': a.message,
            'acknowledged': a.acknowledged,
        }
        for a in alerts
    ]
    return jsonify(data)

@app.route('/api/ack_alert/<int:alert_id>', methods=['POST'])
@roles_required('admin', 'operator')
def ack_alert(alert_id):
    db = Session()
    alert = db.query(Alert).filter_by(id=alert_id).first()
    if alert:
        alert.acknowledged = True
        db.commit()
    db.close()
    return jsonify({'status': 'ok', 'id': alert_id})

@app.route('/api/export_csv')
@login_required
def export_csv():
    """Export all sensor readings as CSV."""
    db = Session()
    readings = db.query(SensorReading).order_by(SensorReading.timestamp).all()
    db.close()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['timestamp', 'voltage', 'current', 'power', 'frequency', 'energy', 'simulated'])
    for r in readings:
        writer.writerow([
            r.timestamp.isoformat(),
            r.voltage,
            r.current,
            r.power,
            r.frequency,
            r.energy,
            r.simulated,
        ])
    output.seek(0)
    return send_file(
        io.BytesIO(output.getvalue().encode()),
        mimetype='text/csv',
        as_attachment=True,
        download_name='sensor_readings.csv',
    )

MODEL_PATH = os.path.join(os.path.dirname(__file__), "models", "load_model.joblib")
METADATA_PATH = os.path.join(os.path.dirname(__file__), "models", "model_metadata.json")

_cached_model = None
_cached_metadata = None

def get_model_and_metadata():
    global _cached_model, _cached_metadata
    if _cached_model is None and os.path.exists(MODEL_PATH):
        try:
            _cached_model = joblib.load(MODEL_PATH)
        except Exception as e:
            app.logger.error(f"Error loading model from {MODEL_PATH}: {e}")
            _cached_model = None
    if _cached_metadata is None and os.path.exists(METADATA_PATH):
        try:
            with open(METADATA_PATH, "r", encoding="utf-8") as f:
                _cached_metadata = json.load(f)
        except Exception as e:
            app.logger.error(f"Error loading metadata from {METADATA_PATH}: {e}")
            _cached_metadata = None
    return _cached_model, _cached_metadata

@app.route('/api/predict')
@login_required
def api_predict():
    """
    Serve 1-step-ahead load forecast using the trained scikit-learn Ridge model.
    Feature order matches models/model_metadata.json exactly:
    [power_lag0, power_lag1, power_lag2, power_rolling_mean_3, voltage, current, frequency, hour_sin, hour_cos]
    """
    model, metadata = get_model_and_metadata()
    if model is None:
        return jsonify({
            "status": "error",
            "message": "Model artifact not found or could not be loaded. Please ensure models/load_model.joblib exists."
        }), 503

    readings = get_latest_readings(limit=3)
    if len(readings) < 3:
        return jsonify({
            "status": "error",
            "message": f"Insufficient historical readings for feature construction. Need at least 3 readings, found {len(readings)}."
        }), 400

    try:
        r0 = readings[0]
        r1 = readings[1]
        r2 = readings[2]

        p_lag0 = float(r0.power)
        p_lag1 = float(r1.power)
        p_lag2 = float(r2.power)
        p_rolling_3 = (p_lag0 + p_lag1 + p_lag2) / 3.0
        voltage = float(r0.voltage)
        current = float(r0.current)
        frequency = float(r0.frequency)

        ts = r0.timestamp
        if isinstance(ts, str):
            ts = datetime.datetime.fromisoformat(ts)
        hour = ts.hour + (ts.minute / 60.0)

        hour_sin = float(np.sin(2.0 * np.pi * hour / 24.0))
        hour_cos = float(np.cos(2.0 * np.pi * hour / 24.0))

        feature_vector = np.array([[
            p_lag0,
            p_lag1,
            p_lag2,
            p_rolling_3,
            voltage,
            current,
            frequency,
            hour_sin,
            hour_cos
        ]], dtype=np.float64)

        pred_w = float(model.predict(feature_vector)[0])
        pred_kw = round(pred_w / 1000.0, 3)
        curr_kw = round(p_lag0 / 1000.0, 3)

        eval_metrics = metadata.get("evaluation_metrics", {}) if metadata else {}

        return jsonify({
            "status": "success",
            "model_type": metadata.get("model_type", "Ridge Regression Pipeline") if metadata else "Ridge Regression Pipeline",
            "library": "scikit-learn",
            "training_data": "Synthetic grid telemetry (diurnal load profile)",
            "target_horizon": "1 step ahead (5 minutes)",
            "current_power_w": round(p_lag0, 2),
            "forecast_power_w": round(pred_w, 2),
            "current_power_kw": curr_kw,
            "forecast_power_kw": pred_kw,
            "delta_kw": round(pred_kw - curr_kw, 3),
            "inputs_used": {
                "power_lag0_w": round(p_lag0, 2),
                "power_lag1_w": round(p_lag1, 2),
                "power_lag2_w": round(p_lag2, 2),
                "power_rolling_mean_3_w": round(p_rolling_3, 2),
                "voltage_v": round(voltage, 2),
                "current_a": round(current, 2),
                "frequency_hz": round(frequency, 2),
                "hour_sin": round(hour_sin, 4),
                "hour_cos": round(hour_cos, 4)
            },
            "evaluation_metrics": eval_metrics
        })
    except Exception as e:
        app.logger.error(f"Inference error in /api/predict: {e}")
        return jsonify({
            "status": "error",
            "message": f"Model inference failed: {str(e)}"
        }), 500

@app.route('/api/renewables')
@login_required
def api_renewables():
    """
    Calculate simulated rooftop solar photovoltaic (PV) generation and energy flows.
    """
    latest_readings = get_latest_readings(limit=1)
    if not latest_readings:
        return jsonify({
            "status": "error",
            "message": "No historical sensor readings found in database to evaluate renewable flows."
        }), 404

    latest = latest_readings[0]

    # 1. Parameter Validation: capacity_kw (default 5.0 kW, valid [0.0, 50.0])
    capacity_param = request.args.get('capacity_kw', '5.0')
    try:
        capacity_kw = float(capacity_param)
        if not math.isfinite(capacity_kw) or capacity_kw < 0.0 or capacity_kw > 50.0:
            return jsonify({
                "status": "error",
                "message": "Invalid 'capacity_kw'. Must be a finite number between 0.0 and 50.0 kW inclusive."
            }), 400
    except (ValueError, TypeError):
        return jsonify({
            "status": "error",
            "message": "Invalid 'capacity_kw'. Must be a valid numeric value."
        }), 400

    # 2. Parameter Validation: weather (default 0.85, valid [0.0, 1.0])
    weather_param = request.args.get('weather', '0.85')
    try:
        weather = float(weather_param)
        if not math.isfinite(weather) or weather < 0.0 or weather > 1.0:
            return jsonify({
                "status": "error",
                "message": "Invalid 'weather' factor. Must be a finite number between 0.0 and 1.0 inclusive."
            }), 400
    except (ValueError, TypeError):
        return jsonify({
            "status": "error",
            "message": "Invalid 'weather' factor. Must be a valid numeric value."
        }), 400

    # 3. Parameter Validation: hour
    ts = latest.timestamp
    if isinstance(ts, str):
        try:
            ts = datetime.datetime.fromisoformat(ts)
        except Exception:
            ts = datetime.datetime.utcnow()

    hour_param = request.args.get('hour')
    if hour_param is not None:
        try:
            hour = float(hour_param)
            if not math.isfinite(hour) or hour < 0.0 or hour >= 24.0:
                return jsonify({
                    "status": "error",
                    "message": "Invalid 'hour'. Must be a finite number between 0.0 (inclusive) and 24.0 (exclusive)."
                }), 400
        except (ValueError, TypeError):
            return jsonify({
                "status": "error",
                "message": "Invalid 'hour'. Must be a valid numeric value."
            }), 400
    else:
        hour = ts.hour + (ts.minute / 60.0) + (ts.second / 3600.0)

    # 4. Daylight Generation Curve
    if 6.0 <= hour <= 18.0:
        daylight_factor = math.sin(math.pi * (hour - 6.0) / 12.0)
    else:
        daylight_factor = 0.0
    daylight_factor = max(0.0, daylight_factor)

    # 5. Energy Flow Calculations
    power_w = float(latest.power)
    demand_kw = round(power_w / 1000.0, 4)

    solar_output_kw = round(capacity_kw * daylight_factor * weather, 4)
    self_consumed_kw = round(min(demand_kw, solar_output_kw), 4)
    grid_import_kw = round(max(0.0, demand_kw - solar_output_kw), 4)
    solar_export_kw = round(max(0.0, solar_output_kw - demand_kw), 4)
    net_grid_flow_kw = round(grid_import_kw - solar_export_kw, 4)

    if demand_kw > 0.0:
        renewable_contribution_pct = round((self_consumed_kw / demand_kw) * 100.0, 2)
    elif solar_output_kw > 0.0:
        renewable_contribution_pct = 100.0
    else:
        renewable_contribution_pct = 0.0

    if net_grid_flow_kw > 0.0001:
        grid_status = "Importing from Grid"
    elif net_grid_flow_kw < -0.0001:
        grid_status = "Exporting to Grid"
    else:
        grid_status = "Balanced (Net Zero)"

    return jsonify({
        "status": "success",
        "simulation_type": "Synthetic rooftop PV solar generation model",
        "timestamp": ts.isoformat() if hasattr(ts, 'isoformat') else str(ts),
        "calculation_hour": round(hour, 4),
        "timezone_policy": "UTC (GridNetX standard stored timestamp)",
        "parameters": {
            "capacity_kw": capacity_kw,
            "weather_factor": weather,
            "daylight_factor": round(daylight_factor, 4)
        },
        "energy_flows": {
            "demand_w": round(power_w, 2),
            "demand_kw": demand_kw,
            "solar_output_kw": solar_output_kw,
            "self_consumed_kw": self_consumed_kw,
            "grid_import_kw": grid_import_kw,
            "solar_export_kw": solar_export_kw,
            "net_grid_flow_kw": net_grid_flow_kw,
            "renewable_contribution_pct": renewable_contribution_pct
        },
        "grid_status": grid_status,
        "units": {
            "instantaneous_power": "kW",
            "raw_demand": "Watts",
            "renewable_contribution": "%"
        },
        "simulation_note": "Solar generation and net energy flows are simulated for academic demonstration and do not represent physical hardware measurements."
    })

# ─── Location-Based Synthetic Demand Explorer APIs ───
@app.route('/api/location/search')
@login_required
def api_location_search():
    """
    Search for locations using Nominatim OpenStreetMap geocoder.
    Complies with OSM Nominatim usage policy (rate limiting, attribution, User-Agent).
    Returns selectable candidates with locality, district, state, and coordinates.
    """
    q = request.args.get('q', '').strip()
    if not q:
        return jsonify({"status": "error", "message": "Search query parameter 'q' is required."}), 400

    limit = request.args.get('limit', 5)
    try:
        limit = min(max(int(limit), 1), 10)
    except (ValueError, TypeError):
        limit = 5

    results, error_msg = geocode_location(q, limit=limit)
    if error_msg and not results:
        return jsonify({"status": "error", "message": error_msg, "results": []}), 404

    return jsonify({
        "status": "success",
        "query": q,
        "count": len(results),
        "results": results
    })


@app.route('/api/location/demand')
@login_required
def api_location_demand():
    """
    Generate synthetic, reproducible electricity demand and multi-horizon forecasts
    (+15m, +30m, +60m) for a specified location. Does NOT mutate database tables or alerts.
    """
    name = request.args.get('name', '').strip()
    lat_str = request.args.get('lat')
    lon_str = request.args.get('lon')
    display_name = request.args.get('display_name', '').strip()
    district = request.args.get('district', '').strip()
    state = request.args.get('state', '').strip()

    # If coordinates provided directly, validate and generate profile
    if lat_str is not None and lon_str is not None and name:
        try:
            lat = float(lat_str)
            lon = float(lon_str)
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Invalid latitude or longitude format."}), 400

        profile = generate_location_demand_profile(
            name=name,
            lat=lat,
            lon=lon,
            display_name=display_name or name,
            district=district,
            state=state
        )
        return jsonify(profile)

    # Otherwise, resolve by place name query
    q = request.args.get('q', '').strip() or name
    if not q:
        return jsonify({"status": "error", "message": "Location name or coordinates required."}), 400

    results, error_msg = geocode_location(q, limit=1)
    if not results:
        return jsonify({"status": "error", "message": error_msg or f"Location '{q}' could not be resolved."}), 404

    top = results[0]
    profile = generate_location_demand_profile(
        name=top["name"],
        lat=top["lat"],
        lon=top["lon"],
        display_name=top["display_name"],
        district=top.get("district", ""),
        state=top.get("state", "")
    )
    return jsonify(profile)


@app.route('/api/location/telemetry')
@login_required
def api_location_telemetry():
    """
    Retrieve place-specific electricity readings, demand, supply, surplus/shortfall,
    forecast horizons, and area comparisons for the Live Monitoring module.
    Supports any searched city, town, district, or place.
    """
    place_name = request.args.get('place', '').strip()
    if not place_name:
        return jsonify({"status": "error", "message": "Location parameter 'place' is required."}), 400

    lat_str = request.args.get('lat')
    lon_str = request.args.get('lon')
    lat = None
    lon = None
    if lat_str is not None and lon_str is not None:
        try:
            lat = float(lat_str)
            lon = float(lon_str)
            if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                return jsonify({"status": "error", "message": "Coordinates out of bounds."}), 400
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Invalid latitude or longitude."}), 400

    display_name = request.args.get('display_name', '').strip()
    district = request.args.get('district', '').strip()
    state = request.args.get('state', '').strip()

    data = get_place_telemetry(
        place_name=place_name,
        lat=lat,
        lon=lon,
        display_name=display_name,
        district=district,
        state=state
    )
    if data.get("status") == "error":
        return jsonify(data), 404
    return jsonify(data)


# ─── GridNetX AI Assistant Endpoint ───
@app.route('/api/chat', methods=['POST'])
@login_required
def api_chat():
    """
    Intelligent Local AI Assistant endpoint for GridNetX telemetry explanations,
    fault summaries, ML forecast interpretation, and energy savings.
    """
    data = request.get_json() or {}
    user_msg = data.get('message', '')
    res = process_chat_message(
        user_message=user_msg,
        current_user=g.current_user,
        Session=Session,
        get_latest_readings=get_latest_readings,
        get_all_alerts=get_all_alerts,
        get_model_and_metadata=get_model_and_metadata
    )
    return jsonify(res)

# ─── Flask CLI Management Commands ───
@app.cli.command('create-admin')
@click.option('--username', prompt='Administrator username', help='Username for the administrator.')
@click.password_option(prompt='Administrator password', help='Password for the administrator.')
def create_admin_command(username, password):
    """Safely create or initialize the first administrator account."""
    clean_user = username.strip().lower()
    if len(clean_user) < 3 or not clean_user.replace('_', '').isalnum():
        click.echo("Error: Username must be at least 3 characters and contain only letters, numbers, and underscores.", err=True)
        return
    if len(password) < 8:
        click.echo("Error: Password must be at least 8 characters long.", err=True)
        return

    db = Session()
    existing = db.query(User).filter_by(username=clean_user).first()
    if existing:
        click.echo(f"Error: User '{clean_user}' already exists.", err=True)
        db.close()
        return

    admin_user = User(
        username=clean_user,
        role='admin',
        is_active=True
    )
    admin_user.set_password(password)
    db.add(admin_user)
    db.commit()
    db.close()
    click.echo(f"Administrator '{clean_user}' created successfully.")

@app.cli.command('create-user')
@click.option('--username', prompt='Username', help='Username for the account.')
@click.option('--role', prompt='Role (operator/viewer/admin)', default='operator', type=click.Choice(['operator', 'viewer', 'admin'], case_sensitive=False), help='Role assignment.')
@click.option('--email', default='', help='Email address for alert notifications.')
@click.password_option(prompt='Password', help='Password for the account (min 8 characters).')
def create_user_command(username, role, email, password):
    """Safely provision an operator, viewer, or admin account with masked password entry."""
    clean_user = username.strip().lower()
    clean_role = role.strip().lower()
    clean_email = email.strip()
    if len(clean_user) < 3 or not clean_user.replace('_', '').isalnum():
        click.echo("Error: Username must be at least 3 characters and contain only letters, numbers, and underscores.", err=True)
        return
    if len(password) < 8:
        click.echo("Error: Password must be at least 8 characters long.", err=True)
        return
    if clean_role not in ('operator', 'viewer', 'admin'):
        click.echo("Error: Role must be 'operator', 'viewer', or 'admin'.", err=True)
        return

    db = Session()
    existing = db.query(User).filter_by(username=clean_user).first()
    if existing:
        click.echo(f"Error: User '{clean_user}' already exists.", err=True)
        db.close()
        return

    new_user = User(
        username=clean_user,
        role=clean_role,
        is_active=True,
        email=clean_email if clean_email else None
    )
    new_user.set_password(password)
    db.add(new_user)
    db.commit()
    db.close()
    click.echo(f"User '{clean_user}' with role '{clean_role}' created successfully.")

if __name__ == '__main__':
    app.run(debug=True, port=5000)
