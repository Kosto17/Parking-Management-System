from functools import wraps
from flask import session, redirect, url_for, flash, request
import re
from database import get_db

# Role Groups for clean server-side RBAC
ROLE_LABELS = {
    'owner': 'Parking Owner',
    'general_manager': 'General Manager',
    'admin': 'Parking Administrator',
    'parking_manager': 'Parking Manager',
    'floor_supervisor': 'Floor Supervisor',
    'security_guard': 'Security Guard',
    'technician': 'Lift Technician / Maintenance',
    'cleaner': 'Cleaning Staff',
    'gate_operator': 'Reception / Gate Operator',
    'customer': 'Customer',
    'developer': 'System Developer / Tech Support',
    # Legacy aliases
    'staff': 'Operations Staff',
    'user': 'Customer',
}

TOP_MANAGEMENT_ROLES = ('owner', 'general_manager', 'admin')
PARKING_OPS_ROLES = ('owner', 'general_manager', 'admin', 'parking_manager', 'floor_supervisor', 'gate_operator', 'security_guard', 'staff')
STAFF_MGMT_ROLES = ('owner', 'general_manager', 'admin', 'parking_manager', 'floor_supervisor')
SALARY_ACCESS_ROLES = ('owner', 'general_manager', 'admin')
FINANCE_ACCESS_ROLES = ('owner', 'general_manager', 'admin', 'parking_manager')
SECURITY_ROLES = ('owner', 'general_manager', 'admin', 'parking_manager', 'floor_supervisor', 'security_guard')
TECH_ROLES = ('owner', 'general_manager', 'admin', 'parking_manager', 'floor_supervisor', 'technician')
CLEANING_ROLES = ('owner', 'general_manager', 'admin', 'parking_manager', 'floor_supervisor', 'cleaner')
AUDIT_ACCESS_ROLES = ('owner', 'general_manager', 'admin', 'developer')
CUSTOMER_ROLES = ('customer', 'user')


def is_customer(user):
    return user and user['role'] in CUSTOMER_ROLES


def get_current_user():
    """Retrieves current user dict from DB or None."""
    user_id = session.get('user_id')
    if not user_id:
        return None
    db = get_db()
    cursor = db.cursor()
    cursor.execute(
        "SELECT id, username, full_name, phone, email, role, assigned_floor, is_active FROM users WHERE id = ?",
        (user_id,)
    )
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
    # Flatten if a tuple/list was passed as the first arg
    flat_roles = []
    for item in allowed_roles:
        if isinstance(item, (list, tuple, set)):
            flat_roles.extend(item)
        else:
            flat_roles.append(item)

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if 'user_id' not in session:
                flash('Please log in to continue.', 'warning')
                return redirect(url_for('login', next=request.path))
            user = get_current_user()
            if not user or user['role'] not in flat_roles:
                flash('Access denied: You do not have permission for this module.', 'danger')
                return redirect(url_for('dashboard'))
            return f(*args, **kwargs)
        return decorated_function
    return decorator


def log_audit_event(user_id, username, event_type, description, target_type=None, target_id=None, ip_address=None):
    """Logs security, account, allocation, payment, and operational events to audit_logs."""
    if not ip_address:
        try:
            ip_address = request.remote_addr if request else '127.0.0.1'
        except RuntimeError:
            ip_address = '127.0.0.1'
    try:
        db = get_db()
        cursor = db.cursor()
        cursor.execute("""
            INSERT INTO audit_logs (user_id, username, event_type, description, target_type, target_id, ip_address)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (user_id, username, event_type, description, target_type, str(target_id) if target_id else None, ip_address))
        db.commit()
        db.close()
    except Exception as e:
        print(f"Error logging audit event: {e}")


def create_notification(title, message, ntype='info', category='system', target_role=None, target_user_id=None, action_url=None):
    """Creates a persistent in-app notification."""
    try:
        db = get_db()
        cursor = db.cursor()
        cursor.execute("""
            INSERT INTO notifications (title, message, type, category, target_role, target_user_id, action_url)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (title, message, ntype, category, target_role, target_user_id, action_url))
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
