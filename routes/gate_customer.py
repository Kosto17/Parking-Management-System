import os
import secrets
from datetime import datetime, timedelta
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify
from database import get_db, FLOOR_CONFIG
from auth import (
    login_required, role_required, get_current_user,
    log_audit_event, create_notification, PARKING_OPS_ROLES, TOP_MANAGEMENT_ROLES
)
from services.allocator import allocate_slot_atomic, complete_vehicle_exit
from services.billing import calculate_parking_charge

gate_customer_bp = Blueprint('gate_customer', __name__)


def _check_gate_api_auth():
    """Authorizes Gate Scanner API via X-API-Key header or logged-in ops session."""
    user = get_current_user()
    if user and user['role'] in PARKING_OPS_ROLES:
        return True, user['id']
    api_key = request.headers.get('X-API-Key') or request.args.get('api_key')
    if api_key:
        db = get_db()
        row = db.execute("SELECT value FROM system_settings WHERE key = 'gate_api_key'").fetchone()
        db.close()
        if row and secrets.compare_digest(api_key, row['value']):
            return True, 1
    return False, None


@gate_customer_bp.route('/scanner')
@login_required
@role_required(PARKING_OPS_ROLES)
def scanner():
    """Lightweight Gate Scanner & ANPR Interface."""
    db = get_db()
    api_key_row = db.execute("SELECT value FROM system_settings WHERE key = 'gate_api_key'").fetchone()
    events = db.execute("SELECT * FROM hardware_events ORDER BY id DESC LIMIT 10").fetchall()
    db.close()
    return render_template('scanner.html', gate_api_key=api_key_row['value'] if api_key_row else '', events=events)


@gate_customer_bp.route('/api/gate/scan', methods=['POST'])
def api_gate_scan():
    """API endpoint for Gate Scanner App (Entry ANPR + Atomic Allocation)."""
    ok_auth, actor_id = _check_gate_api_auth()
    if not ok_auth:
        return jsonify({'error': 'Unauthorized Gate API access'}), 401

    data = request.get_json(silent=True) or request.form
    plate = (data.get('vehicle_plate') or '').strip().upper()
    vtype = (data.get('vehicle_type') or 'Sedan').strip()
    customer_name = (data.get('customer_name') or '').strip() or None
    photo_ref = data.get('entry_photo') or 'simulated_entry_capture.jpg'

    if not plate:
        return jsonify({'error': 'Number plate could not be recognized. Manual entry required.'}), 400

    ok, res = allocate_slot_atomic(
        vehicle_plate=plate,
        vehicle_type=vtype,
        entry_by_user_id=actor_id,
        customer_name=customer_name,
        entry_photo=photo_ref,
        immediate_occupy=False,
    )
    if not ok:
        return jsonify(res), 409 if not res.get('blacklisted') else 403

    log_audit_event(actor_id, 'gate_scanner', 'GATE_API_ENTRY', f"Scanner assigned {res['slot_code']} to {plate}", 'session', res['session_id'])
    return jsonify({'success': True, 'simulated': True, **res}), 201


@gate_customer_bp.route('/api/gate/exit', methods=['POST'])
def api_gate_exit():
    """API endpoint for Gate Scanner App (Exit ANPR + Billing + Slot Release)."""
    ok_auth, actor_id = _check_gate_api_auth()
    if not ok_auth:
        return jsonify({'error': 'Unauthorized Gate API access'}), 401

    data = request.get_json(silent=True) or request.form
    plate = (data.get('vehicle_plate') or '').strip().upper()
    if not plate:
        return jsonify({'error': 'Vehicle plate is required for exit scan.'}), 400

    db = get_db()
    sess = db.execute(
        "SELECT id FROM parking_sessions WHERE vehicle_plate = ? COLLATE NOCASE AND status = 'active'",
        (plate,)
    ).fetchone()
    db.close()

    if not sess:
        return jsonify({'error': f'No active parking session found for plate {plate}. Manual verification required.'}), 404

    ok, res = complete_vehicle_exit(sess['id'], actor_id, payment_method=data.get('payment_method', 'Cash'), payment_received=True, exit_photo='simulated_exit_capture.jpg')
    if not ok:
        return jsonify(res), 400

    log_audit_event(actor_id, 'gate_scanner', 'GATE_API_EXIT', f"Scanner exited {plate} from {res['slot_code']}", 'session', sess['id'])
    return jsonify({'success': True, 'simulated': True, **res}), 200


@gate_customer_bp.route('/book', methods=['GET', 'POST'])
@login_required
def customer_book():
    """Optional Customer Booking Portal sharing the exact same centralized atomic allocator."""
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    if request.method == 'POST':
        plate = request.form.get('vehicle_plate', '').strip().upper()
        vtype = request.form.get('vehicle_type', 'Sedan').strip()
        duration_mins = int(request.form.get('duration_minutes') or 120)
        pref_floor = request.form.get('floor_number', '')
        pref_floor_val = int(pref_floor) if pref_floor != '' else None
        pref_section = request.form.get('section', '').strip().upper() or None
        specific_slot_id = request.form.get('slot_id') or None

        billing = calculate_parking_charge(cursor, vtype, duration_mins, booked_minutes=duration_mins)
        est_charge = billing['estimated_charge']

        booking_code = f"PMS2-{secrets.token_hex(3).upper()}"
        qr_token = secrets.token_urlsafe(12)

        ok, res = allocate_slot_atomic(
            vehicle_plate=plate,
            vehicle_type=vtype,
            entry_by_user_id=user['id'],
            customer_name=user['full_name'],
            user_id=user['id'],
            preferred_floor=pref_floor_val,
            preferred_section=pref_section,
            specific_slot_id=int(specific_slot_id) if specific_slot_id else None,
            booked_duration_minutes=duration_mins,
            notes=f"Online Booking {booking_code}",
            immediate_occupy=False,
        )
        if not ok:
            db.close()
            flash(res['error'], 'danger')
            return redirect(url_for('customer_book'))

        now_dt = datetime.now()
        end_dt = now_dt + timedelta(minutes=duration_mins)
        cursor.execute("""
            INSERT INTO bookings (
                booking_code, qr_token, user_id, customer_name, customer_phone,
                vehicle_plate, vehicle_type, slot_id, floor_number, section,
                start_time, end_time, duration_minutes, estimated_charge,
                paid_amount, payment_status, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'simulated_paid', 'confirmed')
        """, (
            booking_code, qr_token, user['id'], user['full_name'], user['phone'],
            plate, vtype, res['slot_id'], res['floor_number'], res['section'],
            now_dt.strftime('%Y-%m-%d %H:%M:%S'), end_dt.strftime('%Y-%m-%d %H:%M:%S'),
            duration_mins, est_charge, est_charge
        ))
        booking_id = cursor.lastrowid
        cursor.execute("UPDATE parking_sessions SET booking_id = ?, paid_amount = ?, estimated_charge = ?, payment_status = 'paid' WHERE id = ?",
                       (booking_id, est_charge, est_charge, res['session_id']))
        cursor.execute("UPDATE parking_slots SET current_booking_id = ?, status = 'reserved', reservation_status = 'reserved' WHERE id = ?",
                       (booking_id, res['slot_id']))
        cursor.execute("""
            INSERT INTO payments (session_id, booking_id, amount, payment_type, payment_method, is_simulated, reference_no, recorded_by)
            VALUES (?, ?, ?, 'payment', 'Simulated Online Pay', 1, ?, ?)
        """, (res['session_id'], booking_id, est_charge, booking_code, user['id']))
        db.commit()
        db.close()

        log_audit_event(user['id'], user['username'], 'BOOKING_CREATED', f"Booking {booking_code} for {plate} at {res['slot_code']}", 'booking', booking_id)
        create_notification('Booking Confirmed', f"Slot {res['slot_code']} ({res['floor_name']}) booked for {plate}.", 'success', 'booking', None, user['id'], '/book')
        flash(f"Booking Confirmed! Code: {booking_code} | Slot {res['slot_code']} ({res['floor_name']}).", 'success')
        return redirect(url_for('customer_book'))

    available_slots = cursor.execute(
        "SELECT * FROM parking_slots WHERE status = 'available' AND reservation_status = 'none' ORDER BY slot_number ASC"
    ).fetchall()
    my_bookings = cursor.execute("""
        SELECT b.*, ps.slot_code, ps.floor_name
        FROM bookings b
        JOIN parking_slots ps ON b.slot_id = ps.id
        WHERE b.user_id = ?
        ORDER BY b.id DESC LIMIT 20
    """, (user['id'],)).fetchall()
    rates = cursor.execute("SELECT * FROM pricing_rules WHERE is_active = 1").fetchall()
    db.close()

    return render_template('book.html', available_slots=available_slots, my_bookings=my_bookings, rates=rates, floor_config=FLOOR_CONFIG)


@gate_customer_bp.route('/bookings/<int:booking_id>/cancel', methods=['POST'])
@login_required
def cancel_booking(booking_id):
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()
    b = cursor.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if not b or (b['user_id'] != user['id'] and user['role'] not in TOP_MANAGEMENT_ROLES):
        db.close()
        flash('Booking not found or unauthorized.', 'danger')
        return redirect(url_for('customer_book'))

    if b['status'] == 'confirmed':
        cursor.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking_id,))
        cursor.execute("UPDATE parking_sessions SET status = 'cancelled', allocation_status = 'cancelled' WHERE booking_id = ? AND status = 'active'", (booking_id,))
        cursor.execute("UPDATE parking_slots SET status = 'available', reservation_status = 'none', current_session_id = NULL, current_booking_id = NULL WHERE id = ?", (b['slot_id'],))
        if b['paid_amount'] > 0:
            cursor.execute("""
                INSERT INTO payments (booking_id, amount, payment_type, payment_method, is_simulated, reference_no, recorded_by)
                VALUES (?, ?, 'refund', 'Simulated Refund', 1, ?, ?)
            """, (booking_id, b['paid_amount'], f"REF-{b['booking_code']}", user['id']))
        db.commit()
        log_audit_event(user['id'], user['username'], 'BOOKING_CANCELLED', f"Cancelled booking {b['booking_code']}", 'booking', booking_id)
        flash(f"Booking {b['booking_code']} cancelled and simulated refund issued.", 'info')
    db.close()
    return redirect(url_for('customer_book'))


@gate_customer_bp.route('/bookings/<int:booking_id>/extend', methods=['POST'])
@login_required
def extend_booking(booking_id):
    user = get_current_user()
    extra_mins = int(request.form.get('extra_minutes') or 60)
    db = get_db()
    cursor = db.cursor()
    b = cursor.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if b and (b['user_id'] == user['id'] or user['role'] in TOP_MANAGEMENT_ROLES) and b['status'] in ('confirmed', 'checked_in'):
        new_dur = b['duration_minutes'] + extra_mins
        end_dt = datetime.strptime(b['end_time'][:19], '%Y-%m-%d %H:%M:%S') + timedelta(minutes=extra_mins)
        cursor.execute("UPDATE bookings SET duration_minutes = ?, end_time = ? WHERE id = ?", (new_dur, end_dt.strftime('%Y-%m-%d %H:%M:%S'), booking_id))
        cursor.execute("UPDATE parking_sessions SET booked_duration_minutes = ?, expected_departure = ? WHERE booking_id = ? AND status = 'active'",
                       (new_dur, end_dt.strftime('%Y-%m-%d %H:%M:%S'), booking_id))
        db.commit()
        flash(f"Extended booking {b['booking_code']} by {extra_mins} minutes.", 'success')
    db.close()
    return redirect(url_for('customer_book'))
