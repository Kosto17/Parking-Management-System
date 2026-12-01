import os
import secrets
from datetime import datetime, timedelta
from flask import (
    Flask, render_template, request, redirect, url_for,
    flash, session, jsonify, send_from_directory
)
from werkzeug.security import generate_password_hash, check_password_hash

from database import get_db, init_db, FLOOR_CONFIG, ALL_ROLES
from auth import (
    login_required, role_required, get_current_user, is_customer,
    log_audit_event, create_notification, validate_password_strength,
    ROLE_LABELS, TOP_MANAGEMENT_ROLES, PARKING_OPS_ROLES,
    FINANCE_ACCESS_ROLES, AUDIT_ACCESS_ROLES, SECURITY_ROLES
)
from services.allocator import (
    allocate_slot_atomic, confirm_slot_arrival,
    check_not_reached_vehicles, complete_vehicle_exit
)
from services.billing import calculate_parking_charge
from services.ml_predictor import predict_hourly_occupancy
from routes.staff_infra import staff_infra_bp
from routes.gate_customer import gate_customer_bp
from routes.finance import finance_bp
from routes.advanced import advanced_bp

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', secrets.token_hex(32))
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(hours=12)

app.register_blueprint(staff_infra_bp)
app.register_blueprint(gate_customer_bp)
app.register_blueprint(finance_bp)
app.register_blueprint(advanced_bp)

with app.app_context():
    init_db()


@app.context_processor
def inject_global_data():
    """Injects current user, role helpers, and unread notifications into all templates."""
    user = get_current_user()
    unread_notifications_count = 0
    currency = '₹'
    hardware_mode = 'simulation'
    if user:
        try:
            db = get_db()
            cursor = db.cursor()
            if user['role'] in TOP_MANAGEMENT_ROLES or user['role'] in SECURITY_ROLES:
                unread_notifications_count = cursor.execute(
                    "SELECT COUNT(*) as count FROM notifications WHERE is_read = 0"
                ).fetchone()['count']
            else:
                unread_notifications_count = cursor.execute(
                    "SELECT COUNT(*) as count FROM notifications WHERE is_read = 0 AND (target_user_id = ? OR target_role = ?)",
                    (user['id'], user['role'])
                ).fetchone()['count']
            cur_row = cursor.execute("SELECT value FROM system_settings WHERE key = 'currency_symbol'").fetchone()
            if cur_row:
                currency = cur_row['value']
            hw_row = cursor.execute("SELECT value FROM system_settings WHERE key = 'hardware_mode'").fetchone()
            if hw_row:
                hardware_mode = hw_row['value']
            db.close()
        except Exception:
            unread_notifications_count = 0

    return {
        'current_user': user,
        'role_labels': ROLE_LABELS,
        'unread_notifications': unread_notifications_count,
        'currency': currency,
        'hardware_mode': hardware_mode,
        'is_ops': bool(user and user['role'] in PARKING_OPS_ROLES),
        'is_mgmt': bool(user and user['role'] in TOP_MANAGEMENT_ROLES),
        'is_finance': bool(user and user['role'] in FINANCE_ACCESS_ROLES),
        'is_audit': bool(user and user['role'] in AUDIT_ACCESS_ROLES),
        'is_customer_role': is_customer(user),
        'now': datetime.now(),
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
        user = cursor.execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone()

        if user and check_password_hash(user['password_hash'], password):
            if not user['is_active']:
                flash('This account has been disabled. Please contact an administrator.', 'danger')
                db.close()
                return render_template('login.html')

            cursor.execute("UPDATE users SET last_login = CURRENT_TIMESTAMP WHERE id = ?", (user['id'],))
            db.commit()
            db.close()

            session.permanent = True
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['role'] = user['role']

            log_audit_event(user['id'], user['username'], 'LOGIN_SUCCESS', f"User {user['username']} ({user['role']}) logged in")
            flash(f"Welcome back, {user['full_name']}!", 'success')
            next_url = request.args.get('next')
            return redirect(next_url or url_for('dashboard'))
        else:
            db.close()
            log_audit_event(None, username or 'unknown', 'LOGIN_FAILED', f"Failed login attempt for '{username}'")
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
        if cursor.execute("SELECT id FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone():
            db.close()
            flash('Username is already taken. Please choose another.', 'danger')
            return render_template('register.html')

        # Strictly enforce 'customer' role for public self-registration
        role = 'customer'
        pwd_hash = generate_password_hash(password)
        cursor.execute("""
            INSERT INTO users (username, password_hash, full_name, phone, role, is_active)
            VALUES (?, ?, ?, ?, ?, 1)
        """, (username, pwd_hash, full_name, phone, role))
        user_id = cursor.lastrowid
        db.commit()
        db.close()

        log_audit_event(user_id, username, 'USER_REGISTERED', f"New customer registered: {username} ({full_name})")
        create_notification('New Customer Registration', f"Customer {full_name} (@{username}) registered.", 'info', 'account', 'admin')

        flash('Account created successfully! You can now log in.', 'success')
        return redirect(url_for('login'))

    return render_template('register.html')


@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        new_password = request.form.get('new_password', '')
        confirm_password = request.form.get('confirm_password', '')

        db = get_db()
        cursor = db.cursor()
        user = cursor.execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone()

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

        cursor.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(new_password), user['id']))
        db.commit()
        db.close()

        log_audit_event(user['id'], user['username'], 'PASSWORD_RESET', f"Password reset completed for {user['username']}")
        create_notification('Security Alert', f"Password was reset for @{user['username']}.", 'warning', 'security', 'admin')
        flash('Your password has been successfully updated! Please log in.', 'success')
        return redirect(url_for('login'))

    return render_template('forgot_password.html')


@app.route('/setup-admin', methods=['GET', 'POST'])
def setup_admin():
    db = get_db()
    cursor = db.cursor()
    admin_count = cursor.execute("SELECT COUNT(*) as count FROM users WHERE role IN ('admin', 'owner')").fetchone()['count']
    current_u = get_current_user()
    if admin_count > 0 and (not current_u or current_u['role'] not in TOP_MANAGEMENT_ROLES):
        db.close()
        flash('Admin setup is already completed. Please log in with existing credentials.', 'info')
        return redirect(url_for('login'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        full_name = request.form.get('full_name', '').strip()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')

        if not username or not full_name or not password or password != confirm_password:
            flash('Please fill all fields and ensure passwords match.', 'warning')
            db.close()
            return render_template('setup_admin.html', admin_count=admin_count)

        is_valid, msg = validate_password_strength(password)
        if not is_valid:
            flash(msg, 'danger')
            db.close()
            return render_template('setup_admin.html', admin_count=admin_count)

        cursor.execute("""
            INSERT INTO users (username, password_hash, full_name, phone, role, is_active)
            VALUES (?, ?, ?, 'Operations', 'admin', 1)
        """, (username, generate_password_hash(password), full_name))
        new_id = cursor.lastrowid
        db.commit()
        db.close()
        log_audit_event(new_id, username, 'ADMIN_SETUP', f"Primary administrator account created: {username}")
        flash('Administrator account created successfully!', 'success')
        return redirect(url_for('login'))

    db.close()
    return render_template('setup_admin.html', admin_count=admin_count)


# -------------------------------------------------------------
# DASHBOARD (ROLE-BASED & MULTI-FLOOR)
# -------------------------------------------------------------
@app.route('/dashboard')
@login_required
def dashboard():
    user = get_current_user()
    # Run arrival deadline monitor on dashboard load
    check_not_reached_vehicles()

    db = get_db()
    cursor = db.cursor()

    # Overall 90-slot status counts
    status_counts = {'available': 0, 'assigned': 0, 'occupied': 0, 'reserved': 0, 'unavailable': 0, 'maintenance': 0}
    for row in cursor.execute("SELECT status, COUNT(*) as count FROM parking_slots GROUP BY status").fetchall():
        status_counts[row['status']] = row['count']

    total_slots = 90
    available_count = status_counts['available']
    occupied_count = status_counts['occupied']
    reserved_assigned_count = status_counts['assigned'] + status_counts['reserved']
    unavailable_count = status_counts['unavailable'] + status_counts['maintenance']
    occupancy_rate = round(((occupied_count + reserved_assigned_count) / total_slots) * 100, 1)

    # Floor-wise summary
    floor_stats = []
    for fnum, fname, sections in FLOOR_CONFIG:
        f_rows = cursor.execute(
            "SELECT status, COUNT(*) as c FROM parking_slots WHERE floor_number = ? GROUP BY status",
            (fnum,)
        ).fetchall()
        f_map = {r['status']: r['c'] for r in f_rows}
        f_occ = f_map.get('occupied', 0)
        f_res = f_map.get('assigned', 0) + f_map.get('reserved', 0)
        f_avail = f_map.get('available', 0)
        f_unavail = f_map.get('unavailable', 0) + f_map.get('maintenance', 0)
        floor_stats.append({
            'floor_number': fnum,
            'floor_name': fname,
            'sections': [s[0] for s in sections],
            'total': 30,
            'available': f_avail,
            'occupied': f_occ,
            'reserved': f_res,
            'unavailable': f_unavail,
            'occupancy_pct': round(((f_occ + f_res) / 30) * 100, 1),
        })

    # Active sessions (customer sees only their own)
    if is_customer(user):
        active_sessions = cursor.execute("""
            SELECT s.*, ps.slot_code, ps.floor_name, ps.section, u.full_name as driver_name
            FROM parking_sessions s
            JOIN parking_slots ps ON s.slot_id = ps.id
            LEFT JOIN users u ON s.user_id = u.id
            WHERE s.status = 'active' AND s.user_id = ?
            ORDER BY s.entry_time DESC
        """, (user['id'],)).fetchall()
    else:
        active_sessions = cursor.execute("""
            SELECT s.*, ps.slot_code, ps.floor_name, ps.section, u.full_name as driver_name, eb.full_name as registered_by
            FROM parking_sessions s
            JOIN parking_slots ps ON s.slot_id = ps.id
            LEFT JOIN users u ON s.user_id = u.id
            JOIN users eb ON s.entry_by_user_id = eb.id
            WHERE s.status = 'active'
            ORDER BY s.entry_time DESC
        """).fetchall()

    # Not-reached alerts for ops/security
    not_reached_alerts = []
    if not is_customer(user):
        not_reached_alerts = cursor.execute("""
            SELECT s.*, ps.slot_code, ps.floor_name, ps.section
            FROM parking_sessions s
            JOIN parking_slots ps ON s.slot_id = ps.id
            WHERE s.status = 'active' AND s.allocation_status = 'not_reached'
            ORDER BY s.assigned_at DESC
        """).fetchall()

    # Finance snapshot (management only)
    today_revenue = 0.0
    pending_payments = 0.0
    if user['role'] in FINANCE_ACCESS_ROLES:
        rev_row = cursor.execute("""
            SELECT COALESCE(SUM(CASE WHEN payment_type = 'payment' THEN amount ELSE -amount END), 0) as rev
            FROM payments WHERE DATE(created_at) = DATE('now')
        """).fetchone()
        today_revenue = round(rev_row['rev'] or 0.0, 2)
        pend_row = cursor.execute("""
            SELECT COALESCE(SUM(MAX(0, estimated_charge - paid_amount)), 0) as pend
            FROM parking_sessions WHERE payment_status = 'pending' AND status = 'completed'
        """).fetchone()
        pending_payments = round(pend_row['pend'] or 0.0, 2)

    # All 90 slots grouped by floor
    all_slots = cursor.execute("""
        SELECT ps.*, s.vehicle_plate, s.vehicle_type, s.entry_time, s.allocation_status, s.customer_name
        FROM parking_slots ps
        LEFT JOIN parking_sessions s ON ps.current_session_id = s.id
        ORDER BY ps.slot_number ASC
    """).fetchall()

    db.close()

    return render_template(
        'dashboard.html',
        total_slots=total_slots,
        available_count=available_count,
        occupied_count=occupied_count,
        reserved_assigned_count=reserved_assigned_count,
        unavailable_count=unavailable_count,
        occupancy_rate=occupancy_rate,
        floor_stats=floor_stats,
        active_sessions=active_sessions,
        not_reached_alerts=not_reached_alerts,
        today_revenue=today_revenue,
        pending_payments=pending_payments,
        all_slots=all_slots,
        status_counts=status_counts,
    )


# -------------------------------------------------------------
# MULTI-FLOOR 90-SLOT MANAGEMENT & INTERACTIVE DETAILS
# -------------------------------------------------------------
@app.route('/slots')
@login_required
def slots():
    check_not_reached_vehicles()
    floor_filter = request.args.get('floor', '0')
    section_filter = request.args.get('section', 'all')
    status_filter = request.args.get('status', 'all')

    db = get_db()
    cursor = db.cursor()

    query = """
        SELECT ps.*, s.vehicle_plate, s.vehicle_type, s.entry_time, s.expected_departure,
               s.id as session_id, s.allocation_status, s.customer_name,
               s.estimated_charge, s.paid_amount, s.payment_status,
               u.full_name as driver_name
        FROM parking_slots ps
        LEFT JOIN parking_sessions s ON ps.current_session_id = s.id
        LEFT JOIN users u ON s.user_id = u.id
        WHERE 1=1
    """
    params = []

    if floor_filter != 'all':
        query += " AND ps.floor_number = ?"
        params.append(int(floor_filter))
    if section_filter != 'all':
        query += " AND ps.section = ?"
        params.append(section_filter.upper())
    if status_filter != 'all':
        query += " AND ps.status = ?"
        params.append(status_filter)

    query += " ORDER BY ps.slot_number ASC"
    slots_list = cursor.execute(query, params).fetchall()

    counts = {'available': 0, 'assigned': 0, 'occupied': 0, 'reserved': 0, 'unavailable': 0, 'maintenance': 0}
    for row in cursor.execute("SELECT status, COUNT(*) as count FROM parking_slots GROUP BY status").fetchall():
        counts[row['status']] = row['count']

    db.close()
    return render_template(
        'slots.html',
        slots=slots_list,
        counts=counts,
        selected_floor=floor_filter,
        selected_section=section_filter,
        selected_status=status_filter,
        floor_config=FLOOR_CONFIG,
    )


@app.route('/api/slots/<int:slot_id>')
@login_required
def api_slot_details(slot_id):
    """Returns rich interactive slot details + recent history for the slot drawer."""
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    slot = cursor.execute("SELECT * FROM parking_slots WHERE id = ?", (slot_id,)).fetchone()
    if not slot:
        db.close()
        return jsonify({'error': 'Slot not found'}), 404

    slot_dict = dict(slot)
    active_session = None
    if slot['current_session_id']:
        sess = cursor.execute("""
            SELECT s.*, u.full_name as owner_name
            FROM parking_sessions s
            LEFT JOIN users u ON s.user_id = u.id
            WHERE s.id = ?
        """, (slot['current_session_id'],)).fetchone()
        if sess:
            # Hide other customers' private info from customer role
            if is_customer(user) and sess['user_id'] != user['id']:
                active_session = {'status': 'occupied', 'private': True}
            else:
                s_dict = dict(sess)
                entry_str = s_dict['entry_time'][:19]
                entry_dt = datetime.strptime(entry_str, '%Y-%m-%d %H:%M:%S')
                dur_mins = max(1, int((datetime.now() - entry_dt).total_seconds() / 60))
                billing = calculate_parking_charge(
                    cursor, s_dict['vehicle_type'], dur_mins, s_dict['booked_duration_minutes']
                )
                s_dict['live_duration_minutes'] = dur_mins
                s_dict['live_estimated_charge'] = billing['estimated_charge']
                s_dict['pending_balance'] = max(0.0, round(billing['estimated_charge'] - float(s_dict['paid_amount'] or 0.0), 2))
                active_session = s_dict

    history_rows = []
    if not is_customer(user):
        history_rows = [dict(r) for r in cursor.execute("""
            SELECT id, vehicle_plate, vehicle_type, customer_name, entry_time, exit_time,
                   duration_minutes, estimated_charge, paid_amount, payment_status, status
            FROM parking_sessions
            WHERE slot_id = ?
            ORDER BY id DESC LIMIT 5
        """, (slot_id,)).fetchall()]

    db.close()
    return jsonify({
        'slot': slot_dict,
        'active_session': active_session,
        'history': history_rows,
    })


@app.route('/slots/<int:slot_id>/toggle-status', methods=['POST'])
@login_required
@role_required(PARKING_OPS_ROLES)
def toggle_slot_status(slot_id):
    """Allows authorized staff to mark slot unavailable/maintenance, restore, or change supported vehicle types."""
    action = request.form.get('action')
    reason = request.form.get('reason', '').strip()
    user = get_current_user()

    db = get_db()
    cursor = db.cursor()
    slot = cursor.execute("SELECT * FROM parking_slots WHERE id = ?", (slot_id,)).fetchone()
    if not slot:
        db.close()
        flash('Parking slot not found.', 'danger')
        return redirect(url_for('slots'))

    if action in ('make_unavailable', 'make_maintenance'):
        if slot['status'] in ('occupied', 'assigned', 'reserved'):
            db.close()
            flash(f"Cannot block {slot['slot_code']} while it is {slot['status'].upper()}.", 'danger')
            return redirect(request.referrer or url_for('slots'))

        new_status = 'maintenance' if action == 'make_maintenance' else 'unavailable'
        reason_text = reason or ('Scheduled Maintenance' if new_status == 'maintenance' else 'Operational Hold')
        cursor.execute("""
            UPDATE parking_slots
            SET status = ?, unavailable_reason = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (new_status, reason_text, slot_id))
        db.commit()
        log_audit_event(user['id'], user['username'], 'SLOT_STATUS_CHANGED', f"{slot['slot_code']} set to {new_status}: {reason_text}", 'slot', slot['slot_code'])
        flash(f"{slot['slot_code']} ({slot['floor_name']}) marked as {new_status.upper()}: {reason_text}.", 'info')

    elif action == 'make_available':
        if slot['status'] in ('occupied', 'assigned') and slot['current_session_id']:
            db.close()
            flash(f"Cannot release {slot['slot_code']} while an active vehicle session exists. Process exit or cancel allocation first.", 'danger')
            return redirect(request.referrer or url_for('slots'))

        cursor.execute("""
            UPDATE parking_slots
            SET status = 'available', reservation_status = 'none', sensor_occupied = 0,
                unavailable_reason = NULL, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (slot_id,))
        db.commit()
        log_audit_event(user['id'], user['username'], 'SLOT_RESTORED', f"{slot['slot_code']} restored to Available", 'slot', slot['slot_code'])
        flash(f"{slot['slot_code']} is now Available.", 'success')

    elif action == 'update_vehicle_types':
        vtypes = request.form.get('supported_vehicle_types', 'All').strip() or 'All'
        cursor.execute("UPDATE parking_slots SET supported_vehicle_types = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (vtypes, slot_id))
        db.commit()
        flash(f"Updated supported vehicle types for {slot['slot_code']} to {vtypes}.", 'success')

    db.close()
    return redirect(request.referrer or url_for('slots'))


# -------------------------------------------------------------
# SMART ENTRY GATE & VEHICLE OPERATIONS
# -------------------------------------------------------------
@app.route('/gate', methods=['GET', 'POST'])
@login_required
@role_required(PARKING_OPS_ROLES)
def gate_operations():
    """
    Smart Entry Gate & Arrival Monitoring Interface.
    Supports walk-in vehicles without any customer app/registration.
    """
    user = get_current_user()
    check_not_reached_vehicles()
    allocation_result = None

    if request.method == 'POST':
        plate = request.form.get('vehicle_plate', '').strip().upper()
        vtype = request.form.get('vehicle_type', 'Sedan').strip()
        customer_name = request.form.get('customer_name', '').strip() or None
        pref_floor = request.form.get('preferred_floor', '')
        pref_floor_val = int(pref_floor) if pref_floor != '' else None
        bypass_bl = request.form.get('bypass_blacklist') == '1' and user['role'] in TOP_MANAGEMENT_ROLES

        ok, res = allocate_slot_atomic(
            vehicle_plate=plate,
            vehicle_type=vtype,
            entry_by_user_id=user['id'],
            customer_name=customer_name,
            preferred_floor=pref_floor_val,
            immediate_occupy=False,
            bypass_blacklist=bypass_bl,
        )
        if ok:
            allocation_result = res
            log_audit_event(user['id'], user['username'], 'GATE_ALLOCATION', f"Assigned {res['slot_code']} ({res['floor_name']}) to {res['vehicle_plate']}", 'session', res['session_id'])
            flash(f"Gate Assigned: {res['direction']}", 'success')
        else:
            flash(res['error'], 'danger')

    db = get_db()
    cursor = db.cursor()
    en_route = cursor.execute("""
        SELECT s.*, ps.slot_code, ps.floor_name, ps.section
        FROM parking_sessions s
        JOIN parking_slots ps ON s.slot_id = ps.id
        WHERE s.status = 'active' AND s.allocation_status IN ('assigned', 'not_reached')
        ORDER BY s.assigned_at DESC
    """).fetchall()
    db.close()

    return render_template('gate.html', allocation_result=allocation_result, en_route=en_route)


@app.route('/sessions/<int:session_id>/confirm-arrival', methods=['POST'])
@login_required
@role_required(PARKING_OPS_ROLES)
def session_confirm_arrival(session_id):
    ok, msg = confirm_slot_arrival(session_id, is_simulated=True)
    flash(msg, 'success' if ok else 'danger')
    return redirect(request.referrer or url_for('gate_operations'))


@app.route('/sessions/<int:session_id>/cancel-allocation', methods=['POST'])
@login_required
@role_required(PARKING_OPS_ROLES)
def session_cancel_allocation(session_id):
    """Allows security/ops to cancel an assigned/not-reached allocation with a reason."""
    user = get_current_user()
    reason = request.form.get('reason', 'Vehicle did not reach assigned slot').strip()
    db = get_db()
    cursor = db.cursor()
    sess = cursor.execute("SELECT * FROM parking_sessions WHERE id = ?", (session_id,)).fetchone()
    if sess and sess['status'] == 'active':
        cursor.execute("""
            UPDATE parking_sessions
            SET status = 'cancelled', allocation_status = 'cancelled',
                exit_time = CURRENT_TIMESTAMP, notes = COALESCE(notes || ' | ', '') || ?
            WHERE id = ?
        """, (f"Cancelled: {reason}", session_id))
        cursor.execute("""
            UPDATE parking_slots
            SET status = 'available', reservation_status = 'none', sensor_occupied = 0,
                current_session_id = NULL, assigned_at = NULL, arrival_deadline = NULL
            WHERE id = ?
        """, (sess['slot_id'],))
        db.commit()
        log_audit_event(user['id'], user['username'], 'ALLOCATION_CANCELLED', f"Cancelled session #{session_id} ({sess['vehicle_plate']}): {reason}", 'session', session_id)
        flash(f"Allocation for {sess['vehicle_plate']} cancelled and slot released.", 'info')
    db.close()
    return redirect(request.referrer or url_for('gate_operations'))


@app.route('/sessions/<int:session_id>/reassign', methods=['POST'])
@login_required
@role_required(PARKING_OPS_ROLES)
def session_reassign(session_id):
    """Reassigns an active vehicle to a new slot atomically."""
    user = get_current_user()
    new_slot_id = request.form.get('new_slot_id')
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")
        sess = cursor.execute("SELECT * FROM parking_sessions WHERE id = ?", (session_id,)).fetchone()
        new_slot = cursor.execute("SELECT * FROM parking_slots WHERE id = ?", (new_slot_id,)).fetchone()
        if not sess or sess['status'] != 'active' or not new_slot or new_slot['status'] != 'available':
            db.rollback()
            db.close()
            flash('Cannot reassign: target slot is not available.', 'danger')
            return redirect(request.referrer or url_for('gate_operations'))

        old_slot_id = sess['slot_id']
        cursor.execute("""
            UPDATE parking_slots
            SET status = 'available', reservation_status = 'none', sensor_occupied = 0,
                current_session_id = NULL, assigned_at = NULL, arrival_deadline = NULL
            WHERE id = ?
        """, (old_slot_id,))

        cursor.execute("""
            UPDATE parking_slots
            SET status = 'assigned', reservation_status = 'assigned', current_session_id = ?,
                assigned_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (session_id, new_slot['id']))

        cursor.execute("""
            UPDATE parking_sessions
            SET slot_id = ?, allocation_status = 'assigned'
            WHERE id = ?
        """, (new_slot['id'], session_id))
        db.commit()
        log_audit_event(user['id'], user['username'], 'SLOT_REASSIGNED', f"Reassigned {sess['vehicle_plate']} to {new_slot['slot_code']}", 'session', session_id)
        flash(f"Vehicle {sess['vehicle_plate']} reassigned to {new_slot['slot_code']} ({new_slot['floor_name']}).", 'success')
    except Exception as e:
        db.rollback()
        flash(f"Reassignment failed: {e}", 'danger')
    db.close()
    return redirect(request.referrer or url_for('gate_operations'))


@app.route('/park', methods=['GET', 'POST'])
@login_required
def park_vehicle():
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    if request.method == 'POST':
        vehicle_plate = request.form.get('vehicle_plate', '').strip().upper()
        vehicle_type = request.form.get('vehicle_type', 'Sedan').strip()
        slot_id = request.form.get('slot_id') or None
        customer_name = request.form.get('customer_name', '').strip() or None
        booked_mins = request.form.get('booked_duration_minutes')
        booked_mins_val = int(booked_mins) if booked_mins else None
        notes = request.form.get('notes', '').strip() or None
        mode = request.form.get('entry_mode', 'immediate')

        ok, res = allocate_slot_atomic(
            vehicle_plate=vehicle_plate,
            vehicle_type=vehicle_type,
            entry_by_user_id=user['id'],
            customer_name=customer_name,
            user_id=user['id'] if is_customer(user) else None,
            specific_slot_id=int(slot_id) if slot_id else None,
            booked_duration_minutes=booked_mins_val,
            notes=notes,
            immediate_occupy=(mode == 'immediate'),
        )
        db.close()
        if ok:
            log_audit_event(user['id'], user['username'], 'VEHICLE_ENTRY', f"Parked {res['vehicle_plate']} in {res['slot_code']} ({res['floor_name']})", 'session', res['session_id'])
            flash(f"Success! {res['direction']}", 'success')
            return redirect(url_for('dashboard'))
        else:
            flash(res['error'], 'danger')
            return redirect(url_for('park_vehicle'))

    available_slots = cursor.execute(
        "SELECT * FROM parking_slots WHERE status = 'available' AND reservation_status = 'none' ORDER BY slot_number ASC"
    ).fetchall()
    preselected_slot = request.args.get('slot_id')
    db.close()
    return render_template('park.html', available_slots=available_slots, preselected_slot=preselected_slot)


@app.route('/exit/<int:session_id>', methods=['POST'])
@login_required
def exit_vehicle(session_id):
    user = get_current_user()
    db = get_db()
    psession = db.execute("SELECT user_id FROM parking_sessions WHERE id = ?", (session_id,)).fetchone()
    db.close()

    if not psession:
        flash('Parking session not found.', 'danger')
        return redirect(url_for('dashboard'))

    if is_customer(user) and psession['user_id'] != user['id']:
        flash('You are not authorized to check out another customer\'s vehicle.', 'danger')
        return redirect(url_for('dashboard'))

    payment_method = request.form.get('payment_method', 'Cash')
    payment_received = request.form.get('payment_received', '1') == '1'

    ok, res = complete_vehicle_exit(session_id, user['id'], payment_method=payment_method, payment_received=payment_received)
    if ok:
        log_audit_event(user['id'], user['username'], 'VEHICLE_EXIT', f"Exited {res['vehicle_plate']} from {res['slot_code']}, Charge={res['estimated_charge']}, Status={res['payment_status']}", 'session', session_id)
        hours = res['duration_minutes'] // 60
        mins = res['duration_minutes'] % 60
        dur_str = f"{hours}h {mins}m" if hours > 0 else f"{mins}m"
        flash(f"Vehicle {res['vehicle_plate']} exited {res['slot_code']}. Duration: {dur_str} | Charge: {res['estimated_charge']} ({res['payment_status'].upper()}).", 'success')
    else:
        flash(res['error'], 'danger')

    return redirect(request.referrer or url_for('dashboard'))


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
        SELECT s.*, ps.slot_code, ps.floor_name, ps.section,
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

    if is_customer(user):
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

    query += " ORDER BY s.id DESC LIMIT 200"
    sessions_list = cursor.execute(query, params).fetchall()
    db.close()

    return render_template('history.html', sessions=sessions_list, plate=plate_filter, status=status_filter, slot=slot_filter, date=date_filter)


# -------------------------------------------------------------
# USER MANAGEMENT (TOP MANAGEMENT ONLY)
# -------------------------------------------------------------
@app.route('/users')
@login_required
@role_required(TOP_MANAGEMENT_ROLES)
def user_management():
    db = get_db()
    users_list = db.execute(
        "SELECT id, username, full_name, phone, role, assigned_floor, is_active, created_at, last_login FROM users ORDER BY id ASC"
    ).fetchall()
    db.close()
    return render_template('users.html', users=users_list, all_roles=ALL_ROLES)


@app.route('/users/create', methods=['POST'])
@login_required
@role_required(TOP_MANAGEMENT_ROLES)
def create_user():
    admin = get_current_user()
    username = request.form.get('username', '').strip()
    full_name = request.form.get('full_name', '').strip()
    phone = request.form.get('phone', '').strip()
    role = request.form.get('role', 'customer')
    password = request.form.get('password', '')

    if not username or not full_name or not password or role not in ALL_ROLES:
        flash('Valid Username, Full Name, Role, and Password are required.', 'warning')
        return redirect(url_for('user_management'))

    is_valid, msg = validate_password_strength(password)
    if not is_valid:
        flash(msg, 'danger')
        return redirect(url_for('user_management'))

    db = get_db()
    cursor = db.cursor()
    if cursor.execute("SELECT id FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone():
        db.close()
        flash('Username already exists.', 'danger')
        return redirect(url_for('user_management'))

    cursor.execute("""
        INSERT INTO users (username, password_hash, full_name, phone, role, is_active)
        VALUES (?, ?, ?, ?, ?, 1)
    """, (username, generate_password_hash(password), full_name, phone, role))
    db.commit()
    db.close()

    log_audit_event(admin['id'], admin['username'], 'USER_CREATED', f"Created user {username} with role '{role}'", 'user', username)
    flash(f"Account '{username}' ({ROLE_LABELS.get(role, role)}) created.", 'success')
    return redirect(url_for('user_management'))


@app.route('/users/<int:target_id>/update-role', methods=['POST'])
@login_required
@role_required(TOP_MANAGEMENT_ROLES)
def update_user_role(target_id):
    admin = get_current_user()
    new_role = request.form.get('role')
    if new_role not in ALL_ROLES or target_id == admin['id']:
        flash('Invalid role operation.', 'danger')
        return redirect(url_for('user_management'))

    db = get_db()
    target = db.execute("SELECT username, role FROM users WHERE id = ?", (target_id,)).fetchone()
    if target:
        db.execute("UPDATE users SET role = ? WHERE id = ?", (new_role, target_id))
        db.commit()
        log_audit_event(admin['id'], admin['username'], 'USER_ROLE_CHANGED', f"Changed role of {target['username']} from {target['role']} to {new_role}", 'user', target_id)
        flash(f"Updated role for {target['username']} to {ROLE_LABELS.get(new_role, new_role)}.", 'success')
    db.close()
    return redirect(url_for('user_management'))


@app.route('/users/<int:target_id>/toggle-status', methods=['POST'])
@login_required
@role_required(TOP_MANAGEMENT_ROLES)
def toggle_user_status(target_id):
    admin = get_current_user()
    if target_id == admin['id']:
        flash('You cannot deactivate your own account.', 'danger')
        return redirect(url_for('user_management'))

    db = get_db()
    target = db.execute("SELECT username, is_active FROM users WHERE id = ?", (target_id,)).fetchone()
    if target:
        new_status = 0 if target['is_active'] else 1
        db.execute("UPDATE users SET is_active = ? WHERE id = ?", (new_status, target_id))
        db.commit()
        label = 'activated' if new_status else 'deactivated'
        log_audit_event(admin['id'], admin['username'], 'USER_STATUS_TOGGLED', f"User {target['username']} {label}", 'user', target_id)
        flash(f"Account for {target['username']} has been {label}.", 'info')
    db.close()
    return redirect(url_for('user_management'))


@app.route('/users/<int:target_id>/delete', methods=['POST'])
@login_required
@role_required(TOP_MANAGEMENT_ROLES)
def delete_user(target_id):
    admin = get_current_user()
    if target_id == admin['id']:
        flash('You cannot delete your own account.', 'danger')
        return redirect(url_for('user_management'))

    db = get_db()
    target = db.execute("SELECT username FROM users WHERE id = ?", (target_id,)).fetchone()
    if target:
        db.execute("DELETE FROM users WHERE id = ?", (target_id,))
        db.commit()
        log_audit_event(admin['id'], admin['username'], 'USER_DELETED', f"Deleted user account: {target['username']}", 'user', target_id)
        flash(f"User '{target['username']}' deleted.", 'success')
    db.close()
    return redirect(url_for('user_management'))


# -------------------------------------------------------------
# AUDIT LOGS, NOTIFICATIONS & ANALYTICS
# -------------------------------------------------------------
@app.route('/audit-logs')
@login_required
@role_required(AUDIT_ACCESS_ROLES)
def audit_logs():
    time_filter = request.args.get('range', '7days')
    search_query = request.args.get('q', '').strip()
    custom_start = request.args.get('start_date', '').strip()
    custom_end = request.args.get('end_date', '').strip()

    db = get_db()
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

    query += " ORDER BY id DESC LIMIT 500"
    logs_list = db.execute(query, params).fetchall()
    db.close()

    return render_template('audit_logs.html', logs=logs_list, selected_range=time_filter, search_query=search_query, start_date=custom_start, end_date=custom_end)


@app.route('/audit-logs/clear', methods=['POST'])
@login_required
@role_required(TOP_MANAGEMENT_ROLES)
def clear_audit_logs():
    admin = get_current_user()
    db = get_db()
    db.execute("DELETE FROM audit_logs")
    db.commit()
    db.close()
    log_audit_event(admin['id'], admin['username'], 'AUDIT_LOGS_CLEARED', f"Audit logs purged by {admin['username']}")
    flash('Audit logs have been purged.', 'info')
    return redirect(url_for('audit_logs'))


@app.route('/notifications')
@login_required
def notifications():
    user = get_current_user()
    db = get_db()
    if user['role'] in TOP_MANAGEMENT_ROLES or user['role'] in SECURITY_ROLES:
        items = db.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT 100").fetchall()
        db.execute("UPDATE notifications SET is_read = 1 WHERE is_read = 0")
    else:
        items = db.execute(
            "SELECT * FROM notifications WHERE target_user_id = ? OR target_role = ? ORDER BY id DESC LIMIT 50",
            (user['id'], user['role'])
        ).fetchall()
        db.execute("UPDATE notifications SET is_read = 1 WHERE target_user_id = ? OR target_role = ?", (user['id'], user['role']))
    db.commit()
    db.close()
    return render_template('notifications.html', notifications=items)


@app.route('/analytics')
@login_required
@role_required(FINANCE_ACCESS_ROLES)
def analytics():
    db = get_db()
    cursor = db.cursor()
    total_sessions = cursor.execute("SELECT COUNT(*) as total FROM parking_sessions").fetchone()['total']
    vehicle_types = cursor.execute("SELECT vehicle_type, COUNT(*) as count FROM parking_sessions GROUP BY vehicle_type").fetchall()
    avg_dur_row = cursor.execute("SELECT AVG(duration_minutes) as avg_duration FROM parking_sessions WHERE status = 'completed'").fetchone()
    avg_duration = round(avg_dur_row['avg_duration'] or 0, 1)
    today_entries = cursor.execute("SELECT COUNT(*) as count FROM parking_sessions WHERE DATE(entry_time) = DATE('now')").fetchone()['count']
    top_slots = cursor.execute("""
        SELECT ps.slot_code, ps.floor_name, COUNT(s.id) as use_count
        FROM parking_slots ps
        LEFT JOIN parking_sessions s ON ps.id = s.slot_id
        GROUP BY ps.id
        ORDER BY use_count DESC
        LIMIT 10
    """).fetchall()
    floor_usage = cursor.execute("""
        SELECT ps.floor_name, COUNT(s.id) as entries, COALESCE(SUM(s.paid_amount), 0) as revenue
        FROM parking_slots ps
        LEFT JOIN parking_sessions s ON ps.id = s.slot_id
        GROUP BY ps.floor_number
        ORDER BY ps.floor_number ASC
    """).fetchall()
    db.close()

    return render_template(
        'analytics.html',
        total_sessions=total_sessions,
        vehicle_types=vehicle_types,
        avg_duration=avg_duration,
        today_entries=today_entries,
        top_slots=top_slots,
        floor_usage=floor_usage,
    )


@app.route('/api/slots-summary')
@login_required
def api_slots_summary():
    db = get_db()
    counts = {'available': 0, 'assigned': 0, 'occupied': 0, 'reserved': 0, 'unavailable': 0, 'maintenance': 0}
    for r in db.execute("SELECT status, COUNT(*) as count FROM parking_slots GROUP BY status").fetchall():
        counts[r['status']] = r['count']
    db.close()
    return jsonify({'total': 90, **counts})


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)
