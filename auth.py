from functools import wraps
from flask import session, redirect, url_for, flash, request, g
import re
from database import get_db

def get_current_user():
    """Retrieves current user dict from DB or None."""
    user_id = session.get('user_id')
    if not user_id:
        return None
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT id, username, full_name, phone, role, is_active FROM users WHERE id = ?", (user_id,))
    user = cursor.fetchone()
    db.close()
    if user and not user['is_active']:
        session.clear()
        return None
    return user

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in to access this page.', 'warning')
            return redirect(url_for('login', next=request.path))
        user = get_current_user()
        if not user:
            flash('Your account has been deactivated or not found.', 'danger')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def role_required(*allowed_roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if 'user_id' not in session:
                flash('Please log in to continue.', 'warning')
                return redirect(url_for('login', next=request.path))
            user = get_current_user()
            if not user or user['role'] not in allowed_roles:
                flash('Access denied: You do not have permission to view or perform this action.', 'danger')
                return redirect(url_for('dashboard'))
            return f(*args, **kwargs)
        return decorated_function
    return decorator

def log_audit_event(user_id, username, event_type, description, ip_address=None):
    """Logs security and account events to audit_logs."""
    if not ip_address:
        ip_address = request.remote_addr if request else '127.0.0.1'
    try:
        db = get_db()
        cursor = db.cursor()
        cursor.execute("""
            INSERT INTO audit_logs (user_id, username, event_type, description, ip_address)
            VALUES (?, ?, ?, ?, ?)
        """, (user_id, username, event_type, description, ip_address))
        db.commit()
        db.close()
    except Exception as e:
        print(f"Error logging audit event: {e}")

def create_notification(title, message, ntype='info'):
    """Creates a persistent system notification."""
    try:
        db = get_db()
        cursor = db.cursor()
        cursor.execute("""
            INSERT INTO notifications (title, message, type)
            VALUES (?, ?, ?)
        """, (title, message, ntype))
        db.commit()
        db.close()
    except Exception as e:
        print(f"Error creating notification: {e}")

def validate_password_strength(password):
    """Validates that password is at least 8 chars and contains both letters and digits."""
    if len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not re.search(r'[A-Za-z]', password):
        return False, "Password must contain at least one letter."
    if not re.search(r'[0-9]', password):
        return False, "Password must contain at least one number."
    return True, ""
