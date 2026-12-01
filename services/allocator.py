from datetime import datetime, timedelta
from database import get_db
from services.billing import calculate_parking_charge


def _is_vehicle_compatible(supported_str, vehicle_type):
    if not supported_str or supported_str.strip() == 'All':
        return True
    allowed = [v.strip().lower() for v in supported_str.split(',')]
    v_norm = (vehicle_type or 'Sedan').strip().lower()
    if v_norm == 'car':
        return 'sedan' in allowed or 'hatchback' in allowed or 'car' in allowed
    return v_norm in allowed


def get_arrival_timeout_seconds(cursor):
    row = cursor.execute(
        "SELECT value FROM system_settings WHERE key = 'arrival_timeout_seconds'"
    ).fetchone()
    try:
        return max(30, int(row['value'])) if row else 180
    except (ValueError, TypeError):
        return 180


def allocate_slot_atomic(
    vehicle_plate,
    vehicle_type='Sedan',
    entry_by_user_id=1,
    customer_name=None,
    user_id=None,
    preferred_floor=None,
    preferred_section=None,
    specific_slot_id=None,
    booking_id=None,
    booked_duration_minutes=None,
    entry_photo=None,
    notes=None,
    immediate_occupy=False,
    bypass_blacklist=False,
):
    """
    Centralized atomic slot allocator used by Entry Gate, Dashboard, and Customer Booking.
    Uses BEGIN IMMEDIATE to prevent double-booking across simultaneous requests.
    Returns (success: bool, result: dict)
    """
    plate = (vehicle_plate or '').strip().upper()
    if len(plate) < 2 or len(plate) > 20:
        return False, {'error': 'Vehicle registration plate must be between 2 and 20 characters.'}

    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")

        # 1. Check restricted/blacklisted vehicles
        if not bypass_blacklist:
            restricted = cursor.execute(
                "SELECT * FROM restricted_vehicles WHERE vehicle_plate = ? COLLATE NOCASE AND is_active = 1",
                (plate,)
            ).fetchone()
            if restricted:
                cursor.execute("""
                    INSERT INTO notifications (title, message, type, category, target_role, action_url)
                    VALUES (?, ?, 'danger', 'security', 'security_guard', '/incidents')
                """, (
                    f"RESTRICTED VEHICLE ALERT: {plate}",
                    f"Blacklisted vehicle {plate} attempted entry. Reason: {restricted['reason']}. Manual security verification required."
                ))
                cursor.execute("""
                    INSERT INTO incidents (incident_type, severity, location, vehicle_plate, description, reported_by, status)
                    VALUES ('Restricted Vehicle Entry', 'high', 'Entry Gate', ?, ?, ?, 'open')
                """, (plate, f"Automatic gate allocation blocked. Reason: {restricted['reason']}", entry_by_user_id))
                cursor.execute("""
                    INSERT INTO audit_logs (user_id, username, event_type, description, target_type, target_id)
                    VALUES (?, 'gate_system', 'BLACKLIST_ALERT', ?, 'vehicle', ?)
                """, (entry_by_user_id, f"Blocked restricted vehicle {plate}: {restricted['reason']}", plate))
                db.commit()
                db.close()
                return False, {
                    'error': f"SECURITY ALERT: Vehicle {plate} is on the restricted list ({restricted['reason']}). Automatic allocation blocked; security notified.",
                    'blacklisted': True,
                }

        # 2. Prevent duplicate active parking session for the same plate
        existing = cursor.execute(
            "SELECT s.id, ps.slot_code FROM parking_sessions s JOIN parking_slots ps ON s.slot_id = ps.id WHERE s.vehicle_plate = ? COLLATE NOCASE AND s.status = 'active'",
            (plate,)
        ).fetchone()
        if existing:
            db.rollback()
            db.close()
            return False, {
                'error': f"Vehicle {plate} already has an active parking session in slot {existing['slot_code']}."
            }

        # 3. Select slot
        selected_slot = None
        if specific_slot_id:
            slot_row = cursor.execute(
                "SELECT * FROM parking_slots WHERE id = ?", (specific_slot_id,)
            ).fetchone()
            if not slot_row:
                db.rollback()
                db.close()
                return False, {'error': 'Selected parking slot does not exist.'}
            if slot_row['status'] != 'available' or slot_row['reservation_status'] != 'none':
                db.rollback()
                db.close()
                return False, {'error': f"Slot {slot_row['slot_code']} is currently {slot_row['status'].upper()} and cannot be assigned."}
            if not _is_vehicle_compatible(slot_row['supported_vehicle_types'], vehicle_type):
                db.rollback()
                db.close()
                return False, {'error': f"Slot {slot_row['slot_code']} does not support {vehicle_type} ({slot_row['supported_vehicle_types']})."}
            selected_slot = slot_row
        else:
            query = "SELECT * FROM parking_slots WHERE status = 'available' AND reservation_status = 'none'"
            params = []
            if preferred_floor is not None and str(preferred_floor).strip() != '':
                query += " AND floor_number = ?"
                params.append(int(preferred_floor))
            if preferred_section:
                query += " AND section = ?"
                params.append(preferred_section.strip().upper())
            query += " ORDER BY distance_score ASC, slot_number ASC"

            candidates = cursor.execute(query, params).fetchall()
            for cand in candidates:
                if _is_vehicle_compatible(cand['supported_vehicle_types'], vehicle_type):
                    selected_slot = cand
                    break

            # Fallback across all floors if preferred floor/section had no compatible slot
            if not selected_slot and (preferred_floor is not None or preferred_section):
                all_cands = cursor.execute(
                    "SELECT * FROM parking_slots WHERE status = 'available' AND reservation_status = 'none' ORDER BY distance_score ASC, slot_number ASC"
                ).fetchall()
                for cand in all_cands:
                    if _is_vehicle_compatible(cand['supported_vehicle_types'], vehicle_type):
                        selected_slot = cand
                        break

        if not selected_slot:
            db.rollback()
            db.close()
            return False, {'error': f"No suitable available parking slots found for {vehicle_type} across all 3 floors."}

        # 4. Lookup customer name if registered user exists
        if not customer_name and user_id:
            u = cursor.execute("SELECT full_name FROM users WHERE id = ?", (user_id,)).fetchone()
            if u:
                customer_name = u['full_name']

        timeout_secs = get_arrival_timeout_seconds(cursor)
        now_dt = datetime.now()
        deadline_dt = now_dt + timedelta(seconds=timeout_secs)
        expected_dep = (now_dt + timedelta(minutes=int(booked_duration_minutes))) if booked_duration_minutes else None

        alloc_status = 'arrived' if immediate_occupy else 'assigned'
        slot_status = 'occupied' if immediate_occupy else 'assigned'
        res_status = 'none' if immediate_occupy else 'assigned'
        sensor_occ = 1 if immediate_occupy else 0

        # 5. Insert parking session
        cursor.execute("""
            INSERT INTO parking_sessions (
                vehicle_plate, vehicle_type, customer_name, slot_id, booking_id, user_id,
                entry_by_user_id, entry_time, expected_departure, booked_duration_minutes,
                allocation_status, assigned_at, arrived_at, arrival_deadline, entry_photo,
                status, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
        """, (
            plate, vehicle_type, customer_name, selected_slot['id'], booking_id, user_id,
            entry_by_user_id, now_dt.strftime('%Y-%m-%d %H:%M:%S'),
            expected_dep.strftime('%Y-%m-%d %H:%M:%S') if expected_dep else None,
            booked_duration_minutes, alloc_status,
            now_dt.strftime('%Y-%m-%d %H:%M:%S'),
            now_dt.strftime('%Y-%m-%d %H:%M:%S') if immediate_occupy else None,
            deadline_dt.strftime('%Y-%m-%d %H:%M:%S'),
            entry_photo, notes
        ))
        session_id = cursor.lastrowid

        # 6. Lock slot immediately
        cursor.execute("""
            UPDATE parking_slots
            SET status = ?, reservation_status = ?, sensor_occupied = ?,
                current_session_id = ?, current_booking_id = ?,
                assigned_at = ?, arrival_deadline = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (
            slot_status, res_status, sensor_occ,
            session_id, booking_id,
            now_dt.strftime('%Y-%m-%d %H:%M:%S'),
            deadline_dt.strftime('%Y-%m-%d %H:%M:%S'),
            selected_slot['id']
        ))

        cursor.execute("""
            INSERT INTO hardware_events (source_type, source_id, event_name, payload, is_simulated)
            VALUES ('gate', 'CAM-ENTRY', 'SLOT_ALLOCATED', ?, 1)
        """, (f"Plate={plate}, Slot={selected_slot['slot_code']}, Floor={selected_slot['floor_name']}",))

        db.commit()
        db.close()
        return True, {
            'session_id': session_id,
            'slot_id': selected_slot['id'],
            'slot_code': selected_slot['slot_code'],
            'floor_number': selected_slot['floor_number'],
            'floor_name': selected_slot['floor_name'],
            'section': selected_slot['section'],
            'vehicle_plate': plate,
            'vehicle_type': vehicle_type,
            'allocation_status': alloc_status,
            'slot_status': slot_status,
            'arrival_deadline': deadline_dt.strftime('%Y-%m-%d %H:%M:%S'),
            'direction': f"Proceed towards {selected_slot['floor_name']}, Section {selected_slot['section']}, Slot {selected_slot['slot_code']}.",
        }
    except Exception as e:
        db.rollback()
        db.close()
        return False, {'error': f"Allocation failed safely: {str(e)}"}


def confirm_slot_arrival(session_id, is_simulated=True):
    """Confirms vehicle physically reached its assigned slot (sensor -> occupied)."""
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")
        sess = cursor.execute("SELECT * FROM parking_sessions WHERE id = ?", (session_id,)).fetchone()
        if not sess or sess['status'] != 'active':
            db.rollback()
            db.close()
            return False, 'Active session not found.'

        now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        cursor.execute("""
            UPDATE parking_sessions
            SET allocation_status = 'arrived', arrived_at = ?
            WHERE id = ?
        """, (now_str, session_id))

        cursor.execute("""
            UPDATE parking_slots
            SET status = 'occupied', reservation_status = 'none', sensor_occupied = 1,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (sess['slot_id'],))

        cursor.execute("""
            INSERT INTO hardware_events (source_type, source_id, event_name, payload, is_simulated)
            VALUES ('sensor', ?, 'ARRIVAL_CONFIRMED', ?, ?)
        """, (f"SENSOR-S{sess['slot_id']}", f"Session={session_id}, Plate={sess['vehicle_plate']}", 1 if is_simulated else 0))

        db.commit()
        db.close()
        return True, 'Vehicle arrival confirmed by sensor. Slot is now Occupied.'
    except Exception as e:
        db.rollback()
        db.close()
        return False, str(e)


def check_not_reached_vehicles():
    """
    Detects active sessions whose arrival_deadline passed without sensor confirmation.
    Generates alerts for security guards and floor supervisors without releasing the slot.
    Returns count of newly flagged sessions.
    """
    db = get_db()
    cursor = db.cursor()
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    overdue = cursor.execute("""
        SELECT s.*, ps.slot_code, ps.floor_name, ps.floor_number, ps.section
        FROM parking_sessions s
        JOIN parking_slots ps ON s.slot_id = ps.id
        WHERE s.status = 'active'
          AND s.allocation_status = 'assigned'
          AND s.arrival_deadline IS NOT NULL
          AND s.arrival_deadline < ?
    """, (now_str,)).fetchall()

    flagged = 0
    for row in overdue:
        cursor.execute(
            "UPDATE parking_sessions SET allocation_status = 'not_reached' WHERE id = ?",
            (row['id'],)
        )
        msg = (
            f"Vehicle {row['vehicle_plate']} assigned to {row['floor_name']}, "
            f"Section {row['section']}, Slot {row['slot_code']} at {row['assigned_at']} "
            f"has NOT reached its slot. Security verification required."
        )
        cursor.execute("""
            INSERT INTO notifications (title, message, type, category, target_role, action_url)
            VALUES (?, ?, 'warning', 'not_reached', 'security_guard', '/slots')
        """, (f"Assigned Vehicle Not Reached: {row['vehicle_plate']}", msg))

        cursor.execute("""
            INSERT INTO incidents (incident_type, severity, location, vehicle_plate, description, status)
            VALUES ('Vehicle Not Reached', 'medium', ?, ?, ?, 'open')
        """, (f"{row['floor_name']} - Section {row['section']} - {row['slot_code']}", row['vehicle_plate'], msg))
        flagged += 1

    if flagged:
        db.commit()
    db.close()
    return flagged


def complete_vehicle_exit(session_id, exit_by_user_id, payment_method='Cash', payment_received=True, exit_photo=None):
    """
    Verifies exit, calculates duration & charges, records payment if received,
    closes session, and releases the parking slot.
    """
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE;")
        sess = cursor.execute("""
            SELECT s.*, ps.slot_code, ps.floor_name, ps.section
            FROM parking_sessions s
            JOIN parking_slots ps ON s.slot_id = ps.id
            WHERE s.id = ?
        """, (session_id,)).fetchone()

        if not sess:
            db.rollback()
            db.close()
            return False, {'error': 'Parking session not found.'}
        if sess['status'] != 'active':
            db.rollback()
            db.close()
            return False, {'error': 'This parking session is already closed.'}

        entry_str = sess['entry_time'][:19] if isinstance(sess['entry_time'], str) else str(sess['entry_time'])[:19]
        entry_dt = datetime.strptime(entry_str, '%Y-%m-%d %H:%M:%S')
        exit_dt = datetime.now()
        duration_minutes = max(1, int((exit_dt - entry_dt).total_seconds() / 60))

        billing = calculate_parking_charge(
            cursor,
            sess['vehicle_type'],
            duration_minutes,
            booked_minutes=sess['booked_duration_minutes']
        )
        est_charge = billing['estimated_charge']
        already_paid = float(sess['paid_amount'] or 0.0)
        balance_due = max(0.0, round(est_charge - already_paid, 2))

        new_paid = already_paid
        pay_status = sess['payment_status']
        if payment_received:
            if balance_due > 0:
                cursor.execute("""
                    INSERT INTO payments (session_id, booking_id, amount, payment_type, payment_method, is_simulated, recorded_by)
                    VALUES (?, ?, ?, 'payment', ?, 0, ?)
                """, (session_id, sess['booking_id'], balance_due, payment_method, exit_by_user_id))
                new_paid = round(already_paid + balance_due, 2)
            pay_status = 'paid'
        else:
            pay_status = 'pending' if balance_due > 0 else 'paid'

        cursor.execute("""
            UPDATE parking_sessions
            SET status = 'completed',
                allocation_status = 'completed',
                exit_time = ?,
                duration_minutes = ?,
                overtime_minutes = ?,
                estimated_charge = ?,
                paid_amount = ?,
                payment_status = ?,
                payment_method = ?,
                exit_by_user_id = ?,
                exit_photo = COALESCE(?, exit_photo)
            WHERE id = ?
        """, (
            exit_dt.strftime('%Y-%m-%d %H:%M:%S'),
            duration_minutes,
            billing['overtime_minutes'],
            est_charge,
            new_paid,
            pay_status,
            payment_method,
            exit_by_user_id,
            exit_photo,
            session_id
        ))

        # Release parking slot
        cursor.execute("""
            UPDATE parking_slots
            SET status = 'available',
                reservation_status = 'none',
                sensor_occupied = 0,
                current_session_id = NULL,
                current_booking_id = NULL,
                assigned_at = NULL,
                arrival_deadline = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (sess['slot_id'],))

        if sess['booking_id']:
            cursor.execute("UPDATE bookings SET status = 'completed' WHERE id = ?", (sess['booking_id'],))

        db.commit()
        db.close()
        return True, {
            'session_id': session_id,
            'vehicle_plate': sess['vehicle_plate'],
            'slot_code': sess['slot_code'],
            'floor_name': sess['floor_name'],
            'duration_minutes': duration_minutes,
            'estimated_charge': est_charge,
            'paid_amount': new_paid,
            'payment_status': pay_status,
        }
    except Exception as e:
        db.rollback()
        db.close()
        return False, {'error': f"Exit failed safely: {str(e)}"}
