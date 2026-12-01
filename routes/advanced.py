from flask import Blueprint, render_template, request, redirect, url_for, flash, send_file, jsonify
import os
from database import get_db
from auth import (
    login_required, role_required, get_current_user,
    log_audit_event, create_notification,
    SECURITY_ROLES, TECH_ROLES, TOP_MANAGEMENT_ROLES, AUDIT_ACCESS_ROLES, PARKING_OPS_ROLES
)
from services.backup import create_db_backup, list_backups, restore_db_backup, BACKUP_DIR
from services.ml_predictor import predict_hourly_occupancy

advanced_bp = Blueprint('advanced', __name__)


@advanced_bp.route('/incidents', methods=['GET', 'POST'])
@login_required
@role_required(SECURITY_ROLES + PARKING_OPS_ROLES)
def incidents():
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'create_incident':
            itype = request.form.get('incident_type', 'Security Incident').strip()
            severity = request.form.get('severity', 'medium')
            location = request.form.get('location', 'Ground Floor').strip()
            plate = request.form.get('vehicle_plate', '').strip().upper() or None
            desc = request.form.get('description', '').strip()
            if desc:
                cursor.execute("""
                    INSERT INTO incidents (incident_type, severity, location, vehicle_plate, description, reported_by, status)
                    VALUES (?, ?, ?, ?, ?, ?, 'open')
                """, (itype, severity, location, plate, desc, user['id']))
                db.commit()
                if severity in ('high', 'emergency'):
                    create_notification(
                        f"EMERGENCY ALERT: {itype}",
                        f"Location: {location}. {desc}",
                        'danger', 'emergency', None, None, '/incidents'
                    )
                log_audit_event(user['id'], user['username'], 'INCIDENT_REPORTED', f"Reported {severity} {itype} at {location}", 'incident')
                flash('Incident reported.', 'warning' if severity != 'emergency' else 'danger')

        elif action == 'resolve_incident':
            inc_id = request.form.get('incident_id')
            res_notes = request.form.get('resolution_notes', 'Resolved by staff').strip()
            cursor.execute("""
                UPDATE incidents SET status = 'resolved', resolution_notes = ?, resolved_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (res_notes, inc_id))
            db.commit()
            log_audit_event(user['id'], user['username'], 'INCIDENT_RESOLVED', f"Resolved incident #{inc_id}", 'incident', inc_id)
            flash('Incident marked as resolved.', 'success')

    inc_list = cursor.execute("SELECT * FROM incidents ORDER BY id DESC LIMIT 100").fetchall()
    db.close()
    return render_template('incidents.html', incidents=inc_list)


@advanced_bp.route('/blacklist', methods=['GET', 'POST'])
@login_required
@role_required(SECURITY_ROLES)
def blacklist():
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'add_vehicle' and user['role'] in TOP_MANAGEMENT_ROLES + ('parking_manager',):
            plate = request.form.get('vehicle_plate', '').strip().upper()
            reason = request.form.get('reason', '').strip()
            if plate and reason:
                try:
                    cursor.execute("""
                        INSERT INTO restricted_vehicles (vehicle_plate, reason, added_by, is_active)
                        VALUES (?, ?, ?, 1)
                    """, (plate, reason, user['id']))
                    db.commit()
                    log_audit_event(user['id'], user['username'], 'BLACKLIST_ADDED', f"Added {plate} to restricted list: {reason}", 'vehicle', plate)
                    flash(f"Vehicle {plate} added to restricted list.", 'warning')
                except Exception as e:
                    flash(f"Could not add vehicle: {e}", 'danger')
        elif action == 'remove_vehicle' and user['role'] in TOP_MANAGEMENT_ROLES + ('parking_manager',):
            rid = request.form.get('restricted_id')
            cursor.execute("UPDATE restricted_vehicles SET is_active = 0 WHERE id = ?", (rid,))
            db.commit()
            flash('Vehicle removed from active restriction.', 'info')

    items = cursor.execute("SELECT * FROM restricted_vehicles WHERE is_active = 1 ORDER BY id DESC").fetchall()
    db.close()
    return render_template('blacklist.html', items=items)


@advanced_bp.route('/maintenance', methods=['GET', 'POST'])
@login_required
@role_required(TECH_ROLES)
def maintenance():
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'create_ticket':
            eq_type = request.form.get('equipment_type', 'Sensor')
            eq_id = request.form.get('equipment_id', '').strip()
            loc = request.form.get('location', '').strip()
            issue = request.form.get('issue_description', '').strip()
            priority = request.form.get('priority', 'medium')
            if eq_id and issue:
                cursor.execute("""
                    INSERT INTO maintenance_tickets (equipment_type, equipment_id, location, issue_description, priority, reported_by)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (eq_type, eq_id, loc, issue, priority, user['id']))
                db.commit()
                create_notification(f"Maintenance Ticket: {eq_type} {eq_id}", f"{loc}: {issue}", 'warning', 'maintenance', 'technician', None, '/maintenance')
                log_audit_event(user['id'], user['username'], 'MAINTENANCE_CREATED', f"Reported {eq_type} {eq_id}: {issue}", 'maintenance')
                flash('Maintenance ticket created.', 'success')

        elif action == 'resolve_ticket':
            tid = request.form.get('ticket_id')
            details = request.form.get('repair_details', '').strip()
            cost = float(request.form.get('repair_cost') or 0.0)
            ticket = cursor.execute("SELECT * FROM maintenance_tickets WHERE id = ?", (tid,)).fetchone()
            if ticket:
                cursor.execute("""
                    UPDATE maintenance_tickets
                    SET status = 'resolved', repair_details = ?, repair_cost = ?, completed_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (details, cost, tid))
                if cost > 0:
                    cursor.execute("""
                        INSERT INTO expenses (category, description, amount, expense_date, recorded_by)
                        VALUES (?, ?, ?, DATE('now'), ?)
                    """, (f"{ticket['equipment_type']} Maintenance", f"{ticket['equipment_id']} repair: {details}", cost, user['id']))
                db.commit()
                log_audit_event(user['id'], user['username'], 'MAINTENANCE_RESOLVED', f"Resolved ticket #{tid}, cost={cost}", 'maintenance', tid)
                flash('Maintenance ticket resolved.', 'success')

    tickets = cursor.execute("SELECT * FROM maintenance_tickets ORDER BY id DESC LIMIT 100").fetchall()
    db.close()
    return render_template('maintenance.html', tickets=tickets)


@advanced_bp.route('/backups', methods=['GET', 'POST'])
@login_required
@role_required(AUDIT_ACCESS_ROLES)
def backups():
    user = get_current_user()
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'create_backup':
            fname, _ = create_db_backup('manual')
            log_audit_event(user['id'], user['username'], 'DB_BACKUP_CREATED', f"Created backup {fname}", 'backup', fname)
            flash(f"Database backup created: {fname}", 'success')
        elif action == 'restore_backup' and user['role'] in TOP_MANAGEMENT_ROLES:
            fname = request.form.get('filename', '')
            ok, msg = restore_db_backup(fname)
            if ok:
                log_audit_event(user['id'], user['username'], 'DB_RESTORED', msg, 'backup', fname)
            flash(msg, 'success' if ok else 'danger')
        elif action == 'update_settings' and user['role'] in TOP_MANAGEMENT_ROLES:
            hw_mode = request.form.get('hardware_mode', 'simulation')
            timeout_secs = request.form.get('arrival_timeout_seconds', '180')
            db = get_db()
            db.execute("UPDATE system_settings SET value = ? WHERE key = 'hardware_mode'", (hw_mode,))
            db.execute("UPDATE system_settings SET value = ? WHERE key = 'arrival_timeout_seconds'", (timeout_secs,))
            db.commit()
            db.close()
            flash('System hardware & timeout settings updated.', 'success')

    db = get_db()
    hw_mode = db.execute("SELECT value FROM system_settings WHERE key = 'hardware_mode'").fetchone()['value']
    timeout_secs = db.execute("SELECT value FROM system_settings WHERE key = 'arrival_timeout_seconds'").fetchone()['value']
    db.close()
    return render_template('backups.html', backups=list_backups(), hw_mode=hw_mode, timeout_secs=timeout_secs)


@advanced_bp.route('/backups/download/<filename>')
@login_required
@role_required(TOP_MANAGEMENT_ROLES)
def download_backup(filename):
    safe_name = os.path.basename(filename)
    path = os.path.join(BACKUP_DIR, safe_name)
    if not os.path.exists(path):
        flash('Backup file not found.', 'danger')
        return redirect(url_for('backups'))
    return send_file(path, as_attachment=True)


@advanced_bp.route('/api/ml/occupancy-prediction')
@login_required
def api_ml_prediction():
    return jsonify(predict_hourly_occupancy())
