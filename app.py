import os
import secrets
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify, g, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash

from database import get_db, init_db
from auth import (
    login_required, role_required, get_current_user,
    log_audit_event, create_notification, validate_password_strength
)

app = Flask(__name__)
# Secure secret key from environment or cryptographically random bytes
app.secret_key = os.environ.get('SECRET_KEY', secrets.token_hex(32))
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(hours=12)

# Ensure database is initialized on startup
with app.app_context():
    init_db()

@app.context_processor
def inject_global_data():
    """Injects current user and notifications count into all templates."""
    user = get_current_user()
    unread_notifications_count = 0
    if user and user['role'] == 'admin':
        try:
            db = get_db()
            cursor = db.cursor()
            cursor.execute("SELECT COUNT(*) as count FROM notifications WHERE is_read = 0;")
            unread_notifications_count = cursor.fetchone()['count']
            db.close()
        except Exception:
            unread_notifications_count = 0
    return {
        'current_user': user,
        'unread_notifications': unread_notifications_count,
        'now': datetime.now()
    }

# -------------------------------------------------------------
# STATIC & PWA ROUTES
# -------------------------------------------------------------
@app.route('/manifest.json')
def manifest():
    return send_from_directory('static', 'manifest.json', mimetype='application/manifest+json')

@app.route('/sw.js')
def service_worker():
    return send_from_directory('static', 'sw.js', mimetype='application/javascript')

# -------------------------------------------------------------
# AUTHENTICATION ROUTES
# -------------------------------------------------------------
@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')

        if not username or not password:
            flash('Please enter both username and password.', 'warning')
            return render_template('login.html')

        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE;", (username,))
        user = cursor.fetchone()

        if user and check_password_hash(user['password_hash'], password):
            if not user['is_active']:
                flash('This account has been disabled. Please contact an administrator.', 'danger')
                db.close()
                return render_template('login.html')

            # Update last login
            cursor.execute("UPDATE users SET last_login = CURRENT_TIMESTAMP WHERE id = ?", (user['id'],))
            db.commit()
            db.close()

            session.permanent = True
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['role'] = user['role']

            log_audit_event(user['id'], user['username'], 'LOGIN_SUCCESS', f"User {user['username']} logged in successfully")
            flash(f"Welcome back, {user['full_name']}!", 'success')
            next_url = request.args.get('next')
            return redirect(next_url or url_for('dashboard'))
        else:
            db.close()
            log_audit_event(None, username or 'unknown', 'LOGIN_FAILED', f"Failed login attempt for username '{username}'")
            flash('Invalid username or password. Please try again.', 'danger')

    return render_template('login.html')

@app.route('/logout')
def logout():
    user = get_current_user()
    if user:
        log_audit_event(user['id'], user['username'], 'LOGOUT', f"User {user['username']} logged out")
    session.clear()
    flash('You have been logged out safely.', 'info')
    return redirect(url_for('login'))

@app.route('/register', methods=['GET', 'POST'])
def register():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        full_name = request.form.get('full_name', '').strip()
        phone = request.form.get('phone', '').strip()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')

        # Server-side validation
        if not username or not full_name or not password:
            flash('Please fill in all required fields.', 'warning')
            return render_template('register.html')

        if password != confirm_password:
            flash('Passwords do not match.', 'danger')
            return render_template('register.html')

        is_valid, msg = validate_password_strength(password)
        if not is_valid:
            flash(msg, 'danger')
            return render_template('register.html')

        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT id FROM users WHERE username = ? COLLATE NOCASE;", (username,))
        if cursor.fetchone():
            db.close()
            flash('Username is already taken. Please choose another.', 'danger')
            return render_template('register.html')

        # Strictly enforce 'user' role for public self-registration
        role = 'user'
        pwd_hash = generate_password_hash(password)

        cursor.execute("""
            INSERT INTO users (username, password_hash, full_name, phone, role, is_active)
            VALUES (?, ?, ?, ?, ?, 1)
        """, (username, pwd_hash, full_name, phone, role))
        user_id = cursor.lastrowid
        db.commit()

        # Audit and Admin Notification
        log_audit_event(user_id, username, 'USER_REGISTERED', f"New account registered: {username} ({full_name})")
        create_notification('New User Registration', f"Parker {full_name} (@{username}) created an account.", 'info')

        db.close()
        flash('Account created successfully! You can now log in.', 'success')
        return redirect(url_for('login'))

    return render_template('register.html')

@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        new_password = request.form.get('new_password', '')
        confirm_password = request.form.get('confirm_password', '')
        security_token = request.form.get('security_token', '').strip()

        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE;", (username,))
        user = cursor.fetchone()

        if not user:
            db.close()
            flash('If that account exists, password reset instructions have been applied.', 'info')
            return redirect(url_for('login'))

        if new_password != confirm_password:
            db.close()
            flash('Passwords do not match.', 'danger')
            return render_template('forgot_password.html', username=username)

        is_valid, msg = validate_password_strength(new_password)
        if not is_valid:
            db.close()
            flash(msg, 'danger')
            return render_template('forgot_password.html', username=username)

        # Update password
        new_hash = generate_password_hash(new_password)
        cursor.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user['id']))
        db.commit()

        log_audit_event(user['id'], user['username'], 'PASSWORD_RESET', f"Password reset completed for {user['username']}")
        create_notification('Security Alert', f"Password was reset for user @{user['username']}.", 'warning')
        db.close()

        flash('Your password has been successfully updated! Please log in.', 'success')
        return redirect(url_for('login'))

    return render_template('forgot_password.html')

@app.route('/setup-admin', methods=['GET', 'POST'])
def setup_admin():
    """Initial Administrator Setup Guide."""
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT COUNT(*) as count FROM users WHERE role = 'admin';")
    admin_count = cursor.fetchone()['count']

    # If admin already exists, require login as admin to access
    current_u = get_current_user()
    if admin_count > 0 and (not current_u or current_u['role'] != 'admin'):
        db.close()
        flash('Admin setup is already completed. Please log in with existing credentials.', 'info')
        return redirect(url_for('login'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        full_name = request.form.get('full_name', '').strip()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')

        if not username or not full_name or not password:
            flash('Please fill in all fields.', 'warning')
            db.close()
            return render_template('setup_admin.html', admin_count=admin_count)

        if password != confirm_password:
            flash('Passwords do not match.', 'danger')
            db.close()
            return render_template('setup_admin.html', admin_count=admin_count)

        is_valid, msg = validate_password_strength(password)
        if not is_valid:
            flash(msg, 'danger')
            db.close()
            return render_template('setup_admin.html', admin_count=admin_count)

        pwd_hash = generate_password_hash(password)
        cursor.execute("""
            INSERT INTO users (username, password_hash, full_name, phone, role, is_active)
            VALUES (?, ?, ?, 'Operations', 'admin', 1)
        """, (username, pwd_hash, full_name))
        new_id = cursor.lastrowid
        db.commit()

        log_audit_event(new_id, username, 'ADMIN_SETUP', f"Primary administrator account created: {username}")
        db.close()
        flash('Administrator account created successfully! You can now log in.', 'success')
        return redirect(url_for('login'))

    db.close()
    return render_template('setup_admin.html', admin_count=admin_count)

# -------------------------------------------------------------
# DASHBOARD
# -------------------------------------------------------------
@app.route('/dashboard')
@login_required
def dashboard():
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    # Slot Status Metrics
    cursor.execute("SELECT status, COUNT(*) as count FROM parking_slots GROUP BY status;")
    status_rows = cursor.fetchall()
    status_counts = {'available': 0, 'occupied': 0, 'unavailable': 0}
    for row in status_rows:
        status_counts[row['status']] = row['count']

    total_slots = 50
    available_count = status_counts['available']
    occupied_count = status_counts['occupied']
    unavailable_count = status_counts['unavailable']
    occupancy_rate = round((occupied_count / total_slots) * 100, 1)

    # Currently parked vehicles (active sessions)
    if user['role'] in ['admin', 'staff']:
        cursor.execute("""
            SELECT s.*, ps.slot_code, ps.zone, u.full_name as driver_name, eb.full_name as registered_by
            FROM parking_sessions s
            JOIN parking_slots ps ON s.slot_id = ps.id
            LEFT JOIN users u ON s.user_id = u.id
            JOIN users eb ON s.entry_by_user_id = eb.id
            WHERE s.status = 'active'
            ORDER BY s.entry_time DESC;
        """)
        active_sessions = cursor.fetchall()
    else:
        # Regular user only sees their own active session
        cursor.execute("""
            SELECT s.*, ps.slot_code, ps.zone, u.full_name as driver_name, eb.full_name as registered_by
            FROM parking_sessions s
            JOIN parking_slots ps ON s.slot_id = ps.id
            LEFT JOIN users u ON s.user_id = u.id
            JOIN users eb ON s.entry_by_user_id = eb.id
            WHERE s.status = 'active' AND s.user_id = ?
            ORDER BY s.entry_time DESC;
        """, (user['id'],))
        active_sessions = cursor.fetchall()

    # Recent parking activity
    if user['role'] in ['admin', 'staff']:
        cursor.execute("""
            SELECT s.*, ps.slot_code, u.full_name as driver_name
            FROM parking_sessions s
            JOIN parking_slots ps ON s.slot_id = ps.id
            LEFT JOIN users u ON s.user_id = u.id
            ORDER BY s.id DESC
            LIMIT 5;
        """)
        recent_activity = cursor.fetchall()
    else:
        cursor.execute("""
            SELECT s.*, ps.slot_code, u.full_name as driver_name
            FROM parking_sessions s
            JOIN parking_slots ps ON s.slot_id = ps.id
            LEFT JOIN users u ON s.user_id = u.id
            WHERE s.user_id = ?
            ORDER BY s.id DESC
            LIMIT 5;
        """, (user['id'],))
        recent_activity = cursor.fetchall()

    # Predefined 50 slots for preview grid
    cursor.execute("""
        SELECT ps.*, s.vehicle_plate, s.vehicle_type, s.entry_time
        FROM parking_slots ps
        LEFT JOIN parking_sessions s ON ps.current_session_id = s.id
        ORDER BY ps.slot_number ASC;
    """)
    all_slots = cursor.fetchall()

    db.close()

    return render_template(
        'dashboard.html',
        total_slots=total_slots,
        available_count=available_count,
        occupied_count=occupied_count,
        unavailable_count=unavailable_count,
        occupancy_rate=occupancy_rate,
        active_sessions=active_sessions,
        recent_activity=recent_activity,
        all_slots=all_slots
    )

# -------------------------------------------------------------
# PARKING SLOTS MANAGEMENT
# -------------------------------------------------------------
@app.route('/slots')
@login_required
def slots():
    zone_filter = request.args.get('zone', 'all')
    status_filter = request.args.get('status', 'all')

    db = get_db()
    cursor = db.cursor()

    query = """
        SELECT ps.*, s.vehicle_plate, s.vehicle_type, s.entry_time, s.id as session_id,
               u.full_name as driver_name
        FROM parking_slots ps
        LEFT JOIN parking_sessions s ON ps.current_session_id = s.id
        LEFT JOIN users u ON s.user_id = u.id
        WHERE 1=1
    """
    params = []

    if zone_filter != 'all':
        query += " AND ps.zone = ?"
        params.append(zone_filter)

    if status_filter != 'all':
        query += " AND ps.status = ?"
        params.append(status_filter)

    query += " ORDER BY ps.slot_number ASC;"

    cursor.execute(query, params)
    slots_list = cursor.fetchall()

    # Counts
    cursor.execute("SELECT status, COUNT(*) as count FROM parking_slots GROUP BY status;")
    counts = {'available': 0, 'occupied': 0, 'unavailable': 0}
    for row in cursor.fetchall():
        counts[row['status']] = row['count']

    db.close()

    return render_template(
        'slots.html',
        slots=slots_list,
        counts=counts,
        selected_zone=zone_filter,
        selected_status=status_filter
    )

@app.route('/slots/<int:slot_id>/toggle-status', methods=['POST'])
@login_required
@role_required('admin', 'staff')
def toggle_slot_status(slot_id):
    """Allows staff/admin to mark a slot unavailable for maintenance or restore to available."""
    action = request.form.get('action') # 'make_unavailable' or 'make_available'
    reason = request.form.get('reason', '').strip()
    user = get_current_user()

    db = get_db()
    cursor = db.cursor()

    cursor.execute("SELECT * FROM parking_slots WHERE id = ?", (slot_id,))
    slot = cursor.fetchone()
    if not slot:
        db.close()
        flash('Parking slot not found.', 'danger')
        return redirect(url_for('slots'))

    if action == 'make_unavailable':
        if slot['status'] == 'occupied':
            db.close()
            flash(f"Cannot mark {slot['slot_code']} unavailable while it is occupied by a parked vehicle.", 'danger')
            return redirect(url_for('slots'))

        if not reason:
            reason = "Maintenance / Inspection"

        cursor.execute("""
            UPDATE parking_slots
            SET status = 'unavailable', unavailable_reason = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (reason, slot_id))
        db.commit()
        log_audit_event(user['id'], user['username'], 'SLOT_MAINTENANCE', f"Slot {slot['slot_code']} marked unavailable: {reason}")
        flash(f"{slot['slot_code']} has been marked as Unavailable ({reason}).", 'info')

    elif action == 'make_available':
        if slot['status'] == 'occupied':
            db.close()
            flash(f"Cannot restore {slot['slot_code']} to available because a vehicle is actively parked in it.", 'danger')
            return redirect(url_for('slots'))

        cursor.execute("""
            UPDATE parking_slots
            SET status = 'available', unavailable_reason = NULL, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (slot_id,))
        db.commit()
        log_audit_event(user['id'], user['username'], 'SLOT_RESTORED', f"Slot {slot['slot_code']} restored to Available")
        flash(f"{slot['slot_code']} is now restored to Available status.", 'success')

    db.close()
    return redirect(request.referrer or url_for('slots'))

# -------------------------------------------------------------
# VEHICLE ENTRY & EXIT (PARKING OPERATIONS)
# -------------------------------------------------------------
@app.route('/park', methods=['GET', 'POST'])
@login_required
def park_vehicle():
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    if request.method == 'POST':
        vehicle_plate = request.form.get('vehicle_plate', '').strip().upper()
        vehicle_type = request.form.get('vehicle_type', 'Car').strip()
        slot_id = request.form.get('slot_id')
        notes = request.form.get('notes', '').strip()

        # Validation
        if not vehicle_plate or not slot_id:
            flash('Vehicle registration plate number and parking slot are required.', 'warning')
            return redirect(url_for('park_vehicle'))

        if len(vehicle_plate) < 2 or len(vehicle_plate) > 16:
            flash('Please enter a valid vehicle registration plate (2-16 characters).', 'danger')
            return redirect(url_for('park_vehicle'))

        # Check for duplicate active parking for this vehicle plate
        cursor.execute("SELECT id, slot_id FROM parking_sessions WHERE vehicle_plate = ? AND status = 'active';", (vehicle_plate,))
        existing_session = cursor.fetchone()
        if existing_session:
            db.close()
            flash(f"Vehicle {vehicle_plate} is already actively parked in another slot! Check out first.", 'danger')
            return redirect(url_for('park_vehicle'))

        # Slot availability check with transaction
        try:
            cursor.execute("BEGIN IMMEDIATE;")
            cursor.execute("SELECT * FROM parking_slots WHERE id = ?;", (slot_id,))
            target_slot = cursor.fetchone()

            if not target_slot:
                db.rollback()
                db.close()
                flash('Selected parking slot does not exist.', 'danger')
                return redirect(url_for('park_vehicle'))

            if target_slot['status'] != 'available':
                db.rollback()
                db.close()
                flash(f"Slot {target_slot['slot_code']} is currently {target_slot['status'].upper()} and cannot be booked.", 'danger')
                return redirect(url_for('park_vehicle'))

            # Regular user is assigned as driver/user_id
            session_user_id = user['id'] if user['role'] == 'user' else None

            # Insert parking session
            cursor.execute("""
                INSERT INTO parking_sessions (
                    vehicle_plate, vehicle_type, slot_id, user_id, entry_by_user_id, status, notes
                ) VALUES (?, ?, ?, ?, ?, 'active', ?)
            """, (vehicle_plate, vehicle_type, slot_id, session_user_id, user['id'], notes))
            new_session_id = cursor.lastrowid

            # Update parking slot status to occupied
            cursor.execute("""
                UPDATE parking_slots
                SET status = 'occupied', current_session_id = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (new_session_id, slot_id))

            db.commit()
            db.close()

            flash(f"Vehicle {vehicle_plate} parked successfully in {target_slot['slot_code']}!", 'success')
            return redirect(url_for('dashboard'))

        except Exception as e:
            db.rollback()
            db.close()
            flash(f"Error parking vehicle: {str(e)}", 'danger')
            return redirect(url_for('park_vehicle'))

    # GET: Prepare available slots list
    cursor.execute("SELECT * FROM parking_slots WHERE status = 'available' ORDER BY slot_number ASC;")
    available_slots = cursor.fetchall()
    preselected_slot = request.args.get('slot_id')

    db.close()
    return render_template('park.html', available_slots=available_slots, preselected_slot=preselected_slot)

@app.route('/exit/<int:session_id>', methods=['POST'])
@login_required
def exit_vehicle(session_id):
    """Processes vehicle checkout and restores parking slot to available."""
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    cursor.execute("""
        SELECT s.*, ps.slot_code
        FROM parking_sessions s
        JOIN parking_slots ps ON s.slot_id = ps.id
        WHERE s.id = ?
    """, (session_id,))
    psession = cursor.fetchone()

    if not psession:
        db.close()
        flash('Parking session not found.', 'danger')
        return redirect(url_for('dashboard'))

    if psession['status'] != 'active':
        db.close()
        flash('This parking session has already been completed.', 'info')
        return redirect(url_for('dashboard'))

    # Regular users can only exit their own vehicle session
    if user['role'] == 'user' and psession['user_id'] != user['id']:
        db.close()
        flash('You are not authorized to check out another user\'s vehicle.', 'danger')
        return redirect(url_for('dashboard'))

    try:
        cursor.execute("BEGIN IMMEDIATE;")

        # Calculate duration
        entry_dt = datetime.strptime(psession['entry_time'], '%Y-%m-%d %H:%M:%S') if isinstance(psession['entry_time'], str) else psession['entry_time']
        exit_dt = datetime.now()
        duration_minutes = max(1, int((exit_dt - entry_dt).total_seconds() / 60))

        # Update session
        cursor.execute("""
            UPDATE parking_sessions
            SET status = 'completed', exit_time = CURRENT_TIMESTAMP,
                duration_minutes = ?, exit_by_user_id = ?
            WHERE id = ?
        """, (duration_minutes, user['id'], session_id))

        # Restore slot to available
        cursor.execute("""
            UPDATE parking_slots
            SET status = 'available', current_session_id = NULL, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (psession['slot_id'],))

        db.commit()
        db.close()

        hours = duration_minutes // 60
        mins = duration_minutes % 60
        duration_str = f"{hours}h {mins}m" if hours > 0 else f"{mins} mins"

        flash(f"Vehicle {psession['vehicle_plate']} exited successfully from {psession['slot_code']}. Duration: {duration_str}.", 'success')
        return redirect(url_for('dashboard'))

    except Exception as e:
        db.rollback()
        db.close()
        flash(f"Error processing vehicle exit: {str(e)}", 'danger')
        return redirect(url_for('dashboard'))

# -------------------------------------------------------------
# PARKING HISTORY & RECORDS
# -------------------------------------------------------------
@app.route('/history')
@login_required
def history():
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    plate_filter = request.args.get('plate', '').strip()
    status_filter = request.args.get('status', 'all')
    slot_filter = request.args.get('slot', '').strip()
    date_filter = request.args.get('date', '').strip()

    query = """
        SELECT s.*, ps.slot_code, ps.zone,
               u.full_name as driver_name,
               eb.full_name as entry_staff,
               xb.full_name as exit_staff
        FROM parking_sessions s
        JOIN parking_slots ps ON s.slot_id = ps.id
        LEFT JOIN users u ON s.user_id = u.id
        LEFT JOIN users eb ON s.entry_by_user_id = eb.id
        LEFT JOIN users xb ON s.exit_by_user_id = xb.id
        WHERE 1=1
    """
    params = []

    # If user is regular parker, strictly filter to their own records
    if user['role'] == 'user':
        query += " AND s.user_id = ?"
        params.append(user['id'])

    if plate_filter:
        query += " AND s.vehicle_plate LIKE ?"
        params.append(f"%{plate_filter}%")

    if status_filter != 'all':
        query += " AND s.status = ?"
        params.append(status_filter)

    if slot_filter:
        query += " AND ps.slot_code LIKE ?"
        params.append(f"%{slot_filter}%")

    if date_filter:
        query += " AND DATE(s.entry_time) = ?"
        params.append(date_filter)

    query += " ORDER BY s.id DESC LIMIT 200;"

    cursor.execute(query, params)
    sessions_list = cursor.fetchall()

    db.close()
    return render_template('history.html', sessions=sessions_list, plate=plate_filter, status=status_filter, slot=slot_filter, date=date_filter)

# -------------------------------------------------------------
# USER MANAGEMENT (ADMIN ONLY)
# -------------------------------------------------------------
@app.route('/users')
@login_required
@role_required('admin')
def user_management():
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT id, username, full_name, phone, role, is_active, created_at, last_login FROM users ORDER BY id ASC;")
    users_list = cursor.fetchall()
    db.close()
    return render_template('users.html', users=users_list)

@app.route('/users/create', methods=['POST'])
@login_required
@role_required('admin')
def create_user():
    admin = get_current_user()
    username = request.form.get('username', '').strip()
    full_name = request.form.get('full_name', '').strip()
    phone = request.form.get('phone', '').strip()
    role = request.form.get('role', 'user')
    password = request.form.get('password', '')

    if not username or not full_name or not password:
        flash('Username, Full Name, and Password are required.', 'warning')
        return redirect(url_for('user_management'))

    if role not in ['admin', 'staff', 'user']:
        flash('Invalid role selected.', 'danger')
        return redirect(url_for('user_management'))

    is_valid, msg = validate_password_strength(password)
    if not is_valid:
        flash(msg, 'danger')
        return redirect(url_for('user_management'))

    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT id FROM users WHERE username = ? COLLATE NOCASE;", (username,))
    if cursor.fetchone():
        db.close()
        flash('Username already exists.', 'danger')
        return redirect(url_for('user_management'))

    pwd_hash = generate_password_hash(password)
    cursor.execute("""
        INSERT INTO users (username, password_hash, full_name, phone, role, is_active)
        VALUES (?, ?, ?, ?, ?, 1)
    """, (username, pwd_hash, full_name, phone, role))
    new_user_id = cursor.lastrowid
    db.commit()

    log_audit_event(admin['id'], admin['username'], 'USER_CREATED', f"Admin created user {username} with role '{role}'")
    db.close()

    flash(f"User account '{username}' ({role}) created successfully.", 'success')
    return redirect(url_for('user_management'))

@app.route('/users/<int:target_id>/update-role', methods=['POST'])
@login_required
@role_required('admin')
def update_user_role(target_id):
    admin = get_current_user()
    new_role = request.form.get('role')

    if new_role not in ['admin', 'staff', 'user']:
        flash('Invalid role specified.', 'danger')
        return redirect(url_for('user_management'))

    if target_id == admin['id']:
        flash('You cannot change your own administrator role.', 'danger')
        return redirect(url_for('user_management'))

    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT username, role FROM users WHERE id = ?", (target_id,))
    target = cursor.fetchone()
    if not target:
        db.close()
        flash('User not found.', 'danger')
        return redirect(url_for('user_management'))

    cursor.execute("UPDATE users SET role = ? WHERE id = ?", (new_role, target_id))
    db.commit()

    log_audit_event(admin['id'], admin['username'], 'USER_ROLE_CHANGED', f"Changed role of {target['username']} from {target['role']} to {new_role}")
    db.close()

    flash(f"Updated role for {target['username']} to {new_role.upper()}.", 'success')
    return redirect(url_for('user_management'))

@app.route('/users/<int:target_id>/toggle-status', methods=['POST'])
@login_required
@role_required('admin')
def toggle_user_status(target_id):
    admin = get_current_user()
    if target_id == admin['id']:
        flash('You cannot deactivate your own account.', 'danger')
        return redirect(url_for('user_management'))

    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT username, is_active FROM users WHERE id = ?", (target_id,))
    target = cursor.fetchone()
    if not target:
        db.close()
        flash('User not found.', 'danger')
        return redirect(url_for('user_management'))

    new_status = 0 if target['is_active'] else 1
    cursor.execute("UPDATE users SET is_active = ? WHERE id = ?", (new_status, target_id))
    db.commit()

    action_label = "activated" if new_status else "deactivated"
    log_audit_event(admin['id'], admin['username'], 'USER_STATUS_TOGGLED', f"User {target['username']} {action_label}")
    db.close()

    flash(f"Account for {target['username']} has been {action_label}.", 'info')
    return redirect(url_for('user_management'))

@app.route('/users/<int:target_id>/delete', methods=['POST'])
@login_required
@role_required('admin')
def delete_user(target_id):
    admin = get_current_user()
    if target_id == admin['id']:
        flash('You cannot delete your own account.', 'danger')
        return redirect(url_for('user_management'))

    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT username FROM users WHERE id = ?", (target_id,))
    target = cursor.fetchone()
    if not target:
        db.close()
        flash('User not found.', 'danger')
        return redirect(url_for('user_management'))

    cursor.execute("DELETE FROM users WHERE id = ?", (target_id,))
    db.commit()

    log_audit_event(admin['id'], admin['username'], 'USER_DELETED', f"Deleted user account: {target['username']}")
    db.close()

    flash(f"User account '{target['username']}' has been permanently deleted.", 'success')
    return redirect(url_for('user_management'))

# -------------------------------------------------------------
# AUDIT LOGS & NOTIFICATIONS (ADMIN ONLY)
# -------------------------------------------------------------
@app.route('/audit-logs')
@login_required
@role_required('admin')
def audit_logs():
    time_filter = request.args.get('range', '7days')
    search_query = request.args.get('q', '').strip()
    custom_start = request.args.get('start_date', '').strip()
    custom_end = request.args.get('end_date', '').strip()

    db = get_db()
    cursor = db.cursor()

    query = "SELECT * FROM audit_logs WHERE 1=1"
    params = []

    if time_filter == 'today':
        query += " AND DATE(created_at) = DATE('now')"
    elif time_filter == '7days':
        query += " AND created_at >= DATE('now', '-7 days')"
    elif time_filter == '30days':
        query += " AND created_at >= DATE('now', '-30 days')"
    elif time_filter == 'custom' and custom_start and custom_end:
        query += " AND DATE(created_at) BETWEEN ? AND ?"
        params.extend([custom_start, custom_end])

    if search_query:
        query += " AND (username LIKE ? OR event_type LIKE ? OR description LIKE ?)"
        params.extend([f"%{search_query}%", f"%{search_query}%", f"%{search_query}%"])

    query += " ORDER BY id DESC LIMIT 500;"

    cursor.execute(query, params)
    logs_list = cursor.fetchall()
    db.close()

    return render_template(
        'audit_logs.html',
        logs=logs_list,
        selected_range=time_filter,
        search_query=search_query,
        start_date=custom_start,
        end_date=custom_end
    )

@app.route('/audit-logs/clear', methods=['POST'])
@login_required
@role_required('admin')
def clear_audit_logs():
    """Admin-only deletion of audit logs with confirmation."""
    admin = get_current_user()
    db = get_db()
    cursor = db.cursor()
    cursor.execute("DELETE FROM audit_logs;")
    db.commit()

    # Log the clear event as the first new record
    log_audit_event(admin['id'], admin['username'], 'AUDIT_LOGS_CLEARED', f"All prior audit logs purged by administrator {admin['username']}")
    db.close()

    flash('Audit logs have been purged.', 'info')
    return redirect(url_for('audit_logs'))

@app.route('/notifications')
@login_required
@role_required('admin')
def notifications():
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT 100;")
    items = cursor.fetchall()

    # Mark all as read
    cursor.execute("UPDATE notifications SET is_read = 1 WHERE is_read = 0;")
    db.commit()
    db.close()

    return render_template('notifications.html', notifications=items)

# -------------------------------------------------------------
# ANALYTICS & REPORTS (ADMIN ONLY)
# -------------------------------------------------------------
@app.route('/analytics')
@login_required
@role_required('admin')
def analytics():
    db = get_db()
    cursor = db.cursor()

    # Total sessions
    cursor.execute("SELECT COUNT(*) as total FROM parking_sessions;")
    total_sessions = cursor.fetchone()['total']

    # Vehicle types distribution
    cursor.execute("SELECT vehicle_type, COUNT(*) as count FROM parking_sessions GROUP BY vehicle_type;")
    vehicle_types = cursor.fetchall()

    # Average parking duration in minutes
    cursor.execute("SELECT AVG(duration_minutes) as avg_duration FROM parking_sessions WHERE status = 'completed';")
    avg_dur_row = cursor.fetchone()
    avg_duration = round(avg_dur_row['avg_duration'] or 0, 1)

    # Today's entries
    cursor.execute("SELECT COUNT(*) as count FROM parking_sessions WHERE DATE(entry_time) = DATE('now');")
    today_entries = cursor.fetchone()['count']

    # Most utilized slots
    cursor.execute("""
        SELECT ps.slot_code, COUNT(s.id) as use_count
        FROM parking_slots ps
        LEFT JOIN parking_sessions s ON ps.id = s.slot_id
        GROUP BY ps.id
        ORDER BY use_count DESC
        LIMIT 10;
    """)
    top_slots = cursor.fetchall()

    db.close()

    return render_template(
        'analytics.html',
        total_sessions=total_sessions,
        vehicle_types=vehicle_types,
        avg_duration=avg_duration,
        today_entries=today_entries,
        top_slots=top_slots
    )

# -------------------------------------------------------------
# API ROUTES (FOR ASYNC SEARCH / LIVE UPDATES)
# -------------------------------------------------------------
@app.route('/api/slots-summary')
@login_required
def api_slots_summary():
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT status, COUNT(*) as count FROM parking_slots GROUP BY status;")
    counts = {'available': 0, 'occupied': 0, 'unavailable': 0}
    for r in cursor.fetchall():
        counts[r['status']] = r['count']
    db.close()
    return jsonify({
        'total': 50,
        'available': counts['available'],
        'occupied': counts['occupied'],
        'unavailable': counts['unavailable']
    })

if __name__ == '__main__':
    # Run locally on all interfaces
    app.run(host='0.0.0.0', port=5000, debug=False)
