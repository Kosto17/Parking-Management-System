from datetime import datetime, date
from flask import Blueprint, render_template, request, redirect, url_for, flash
from database import get_db
from auth import (
    login_required, role_required, get_current_user,
    log_audit_event, create_notification,
    STAFF_MGMT_ROLES, SALARY_ACCESS_ROLES, TECH_ROLES,
    CLEANING_ROLES, SECURITY_ROLES, PARKING_OPS_ROLES
)

staff_infra_bp = Blueprint('staff_infra', __name__)


@staff_infra_bp.route('/employees', methods=['GET', 'POST'])
@login_required
@role_required(STAFF_MGMT_ROLES)
def employees():
    user = get_current_user()
    can_view_salary = user['role'] in SALARY_ACCESS_ROLES
    db = get_db()
    cursor = db.cursor()

    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'create_employee':
            emp_code = request.form.get('emp_code', '').strip().upper()
            name = request.form.get('name', '').strip()
            designation = request.form.get('designation', '').strip()
            department = request.form.get('department', 'Operations').strip()
            phone = request.form.get('phone', '').strip()
            assigned_location = request.form.get('assigned_location', 'Ground Floor').strip()
            shift = request.form.get('shift', 'Morning')
            salary = float(request.form.get('monthly_salary') or 0) if can_view_salary else 0.0

            if not emp_code or not name or not designation:
                flash('Employee ID, Name, and Designation are required.', 'warning')
            else:
                try:
                    cursor.execute("""
                        INSERT INTO employees (emp_code, name, designation, department, phone, assigned_location, joining_date, shift, monthly_salary)
                        VALUES (?, ?, ?, ?, ?, ?, DATE('now'), ?, ?)
                    """, (emp_code, name, designation, department, phone, assigned_location, shift, salary))
                    db.commit()
                    log_audit_event(user['id'], user['username'], 'EMPLOYEE_CREATED', f"Added employee {emp_code} ({name})", 'employee', emp_code)
                    flash(f"Employee {name} ({emp_code}) added.", 'success')
                except Exception as e:
                    flash(f"Could not add employee: {e}", 'danger')

        elif action == 'mark_attendance':
            emp_id = request.form.get('employee_id')
            att_status = request.form.get('status', 'present')
            shift = request.form.get('shift', 'Morning')
            work_hours = float(request.form.get('working_hours') or 8.0)
            ot_hours = float(request.form.get('overtime_hours') or 0.0)
            cursor.execute("""
                INSERT INTO attendance (employee_id, work_date, shift, check_in, working_hours, overtime_hours, status)
                VALUES (?, DATE('now'), ?, CURRENT_TIMESTAMP, ?, ?, ?)
                ON CONFLICT(employee_id, work_date) DO UPDATE SET
                    status = excluded.status,
                    working_hours = excluded.working_hours,
                    overtime_hours = excluded.overtime_hours
            """, (emp_id, shift, work_hours, ot_hours, att_status))
            db.commit()
            flash('Attendance recorded.', 'success')

        elif action == 'request_leave':
            emp_id = request.form.get('employee_id')
            ltype = request.form.get('leave_type', 'Casual')
            sdate = request.form.get('start_date')
            edate = request.form.get('end_date')
            reason = request.form.get('reason', '').strip()
            cursor.execute("""
                INSERT INTO leave_requests (employee_id, leave_type, start_date, end_date, reason)
                VALUES (?, ?, ?, ?, ?)
            """, (emp_id, ltype, sdate, edate, reason))
            db.commit()
            create_notification('New Leave Request', f"Employee #{emp_id} requested {ltype} leave ({sdate} to {edate}).", 'info', 'hr', 'admin', '/employees')
            flash('Leave request submitted.', 'info')

        elif action == 'review_leave':
            leave_id = request.form.get('leave_id')
            decision = request.form.get('decision')
            if decision in ('approved', 'rejected'):
                cursor.execute("UPDATE leave_requests SET status = ?, reviewed_by = ? WHERE id = ?", (decision, user['id'], leave_id))
                db.commit()
                flash(f"Leave request {decision}.", 'success')

        elif action == 'pay_salary' and can_view_salary:
            emp_id = request.form.get('employee_id')
            month_year = request.form.get('month_year') or datetime.now().strftime('%Y-%m')
            emp = cursor.execute("SELECT monthly_salary, name FROM employees WHERE id = ?", (emp_id,)).fetchone()
            if emp:
                ot_pay = float(request.form.get('overtime_pay') or 0.0)
                net = round(float(emp['monthly_salary']) + ot_pay, 2)
                cursor.execute("""
                    INSERT INTO salary_records (employee_id, month_year, base_salary, overtime_pay, net_salary, paid_status, paid_at)
                    VALUES (?, ?, ?, ?, ?, 'paid', CURRENT_TIMESTAMP)
                    ON CONFLICT(employee_id, month_year) DO UPDATE SET
                        overtime_pay = excluded.overtime_pay,
                        net_salary = excluded.net_salary,
                        paid_status = 'paid',
                        paid_at = CURRENT_TIMESTAMP
                """, (emp_id, month_year, emp['monthly_salary'], ot_pay, net))
                cursor.execute("""
                    INSERT INTO expenses (category, description, amount, expense_date, recorded_by)
                    VALUES ('Employee Salaries', ?, ?, DATE('now'), ?)
                """, (f"Salary paid to {emp['name']} ({month_year})", net, user['id']))
                db.commit()
                log_audit_event(user['id'], user['username'], 'SALARY_PAID', f"Paid salary {net} to {emp['name']} for {month_year}", 'employee', emp_id)
                flash(f"Salary recorded for {emp['name']}.", 'success')

    emp_list = cursor.execute("SELECT * FROM employees ORDER BY id ASC").fetchall()
    today_att = cursor.execute("""
        SELECT a.*, e.name, e.emp_code FROM attendance a
        JOIN employees e ON a.employee_id = e.id
        WHERE a.work_date = DATE('now') ORDER BY a.id DESC
    """).fetchall()
    leaves = cursor.execute("""
        SELECT l.*, e.name, e.emp_code FROM leave_requests l
        JOIN employees e ON l.employee_id = e.id
        ORDER BY l.id DESC LIMIT 20
    """).fetchall()
    salaries = []
    if can_view_salary:
        salaries = cursor.execute("""
            SELECT s.*, e.name, e.emp_code FROM salary_records s
            JOIN employees e ON s.employee_id = e.id
            ORDER BY s.id DESC LIMIT 20
        """).fetchall()
    db.close()

    return render_template(
        'employees.html',
        employees=emp_list,
        attendance=today_att,
        leaves=leaves,
        salaries=salaries,
        can_view_salary=can_view_salary,
    )


@staff_infra_bp.route('/lifts', methods=['GET', 'POST'])
@login_required
@role_required(TECH_ROLES)
def lifts():
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    if request.method == 'POST':
        lift_id = request.form.get('lift_id')
        new_status = request.form.get('status')
        current_floor = int(request.form.get('current_floor') or 0)
        notes = request.form.get('notes', '').strip()
        lift = cursor.execute("SELECT * FROM lifts WHERE id = ?", (lift_id,)).fetchone()
        if lift and new_status in ('operational', 'maintenance', 'breakdown'):
            cursor.execute("""
                UPDATE lifts SET status = ?, current_floor = ?, notes = ?,
                    last_maintenance_date = CASE WHEN ? = 'operational' THEN DATE('now') ELSE last_maintenance_date END,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (new_status, current_floor, notes, new_status, lift_id))
            if new_status in ('maintenance', 'breakdown'):
                create_notification(
                    f"Lift Alert: {lift['lift_code']} ({new_status.upper()})",
                    f"{lift['name']} is marked {new_status}. Details: {notes or 'Technician inspection required.'}",
                    'danger' if new_status == 'breakdown' else 'warning',
                    'infrastructure', 'admin', '/lifts'
                )
            db.commit()
            log_audit_event(user['id'], user['username'], 'LIFT_UPDATED', f"{lift['lift_code']} set to {new_status}", 'lift', lift['lift_code'])
            flash(f"{lift['lift_code']} updated to {new_status.upper()}.", 'success')

    lifts_list = cursor.execute("SELECT * FROM lifts ORDER BY id ASC").fetchall()
    db.close()
    return render_template('lifts.html', lifts=lifts_list)


@staff_infra_bp.route('/cameras', methods=['GET', 'POST'])
@login_required
@role_required(TECH_ROLES + SECURITY_ROLES)
def cameras():
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    if request.method == 'POST':
        cam_id = request.form.get('camera_id')
        status = request.form.get('status')
        notes = request.form.get('notes', '').strip()
        cam = cursor.execute("SELECT * FROM cameras WHERE id = ?", (cam_id,)).fetchone()
        if cam and status in ('online', 'offline', 'maintenance'):
            cursor.execute("""
                UPDATE cameras SET status = ?, notes = ?, last_active = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (status, notes, cam_id))
            if status in ('offline', 'maintenance'):
                create_notification(
                    f"Camera Alert: {cam['camera_code']} {status.upper()}",
                    f"{cam['location']} reported {status}. {notes}",
                    'warning', 'infrastructure', 'admin', '/cameras'
                )
            db.commit()
            log_audit_event(user['id'], user['username'], 'CAMERA_UPDATED', f"{cam['camera_code']} set to {status}", 'camera', cam['camera_code'])
            flash(f"{cam['camera_code']} status updated.", 'info')

    cams = cursor.execute("SELECT * FROM cameras ORDER BY id ASC").fetchall()
    db.close()
    return render_template('cameras.html', cameras=cams)


@staff_infra_bp.route('/cleaning', methods=['GET', 'POST'])
@login_required
@role_required(CLEANING_ROLES)
def cleaning():
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'add_task':
            title = request.form.get('title', '').strip()
            floor_num = int(request.form.get('floor_number') or 0)
            emp_id = request.form.get('employee_id') or None
            if title:
                cursor.execute("""
                    INSERT INTO staff_tasks (title, task_type, assigned_to_employee_id, floor_number, assigned_by, status)
                    VALUES (?, 'cleaning', ?, ?, ?, 'pending')
                """, (title, emp_id, floor_num, user['id']))
                db.commit()
                flash('Cleaning task assigned.', 'success')
        elif action in ('complete_task', 'verify_task'):
            task_id = request.form.get('task_id')
            if action == 'complete_task':
                cursor.execute("UPDATE staff_tasks SET status = 'completed', completed_at = CURRENT_TIMESTAMP WHERE id = ?", (task_id,))
            else:
                cursor.execute("UPDATE staff_tasks SET status = 'verified', verified_by = ? WHERE id = ?", (user['id'], task_id))
            db.commit()
            flash('Cleaning task updated.', 'success')

    cleaners = cursor.execute("SELECT * FROM employees WHERE department = 'Cleaning' OR designation LIKE '%Clean%' ORDER BY id ASC").fetchall()
    tasks = cursor.execute("""
        SELECT t.*, e.name as cleaner_name FROM staff_tasks t
        LEFT JOIN employees e ON t.assigned_to_employee_id = e.id
        WHERE t.task_type = 'cleaning'
        ORDER BY t.id DESC LIMIT 50
    """).fetchall()
    db.close()
    return render_template('cleaning.html', cleaners=cleaners, tasks=tasks)


@staff_infra_bp.route('/security', methods=['GET', 'POST'])
@login_required
@role_required(SECURITY_ROLES)
def security():
    db = get_db()
    guards = db.execute("SELECT * FROM employees WHERE department = 'Security' OR designation LIKE '%Guard%' OR designation LIKE '%Security%' ORDER BY id ASC").fetchall()
    alerts = db.execute("""
        SELECT s.*, ps.slot_code, ps.floor_name, ps.section
        FROM parking_sessions s
        JOIN parking_slots ps ON s.slot_id = ps.id
        WHERE s.status = 'active' AND s.allocation_status IN ('assigned', 'not_reached')
        ORDER BY s.assigned_at DESC
    """).fetchall()
    incidents = db.execute("SELECT * FROM incidents ORDER BY id DESC LIMIT 20").fetchall()
    db.close()
    return render_template('security.html', guards=guards, alerts=alerts, incidents=incidents)
