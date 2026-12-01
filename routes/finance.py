from flask import Blueprint, render_template, request, redirect, url_for, flash
from database import get_db
from auth import login_required, role_required, get_current_user, log_audit_event, FINANCE_ACCESS_ROLES, TOP_MANAGEMENT_ROLES

finance_bp = Blueprint('finance', __name__)


@finance_bp.route('/finance', methods=['GET', 'POST'])
@login_required
@role_required(FINANCE_ACCESS_ROLES)
def finance_dashboard():
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'add_expense':
            category = request.form.get('category', 'General Operational').strip()
            description = request.form.get('description', '').strip()
            amount = float(request.form.get('amount') or 0)
            exp_date = request.form.get('expense_date') or ''
            if description and amount > 0:
                cursor.execute("""
                    INSERT INTO expenses (category, description, amount, expense_date, recorded_by)
                    VALUES (?, ?, ?, COALESCE(NULLIF(?, ''), DATE('now')), ?)
                """, (category, description, amount, exp_date, user['id']))
                db.commit()
                log_audit_event(user['id'], user['username'], 'EXPENSE_RECORDED', f"Recorded expense {category}: {amount} ({description})", 'expense')
                flash(f"Expense of {amount} recorded under {category}.", 'success')

        elif action == 'collect_pending':
            sess_id = request.form.get('session_id')
            method = request.form.get('payment_method', 'Cash')
            sess = cursor.execute("SELECT * FROM parking_sessions WHERE id = ?", (sess_id,)).fetchone()
            if sess:
                due = max(0.0, round(float(sess['estimated_charge'] or 0) - float(sess['paid_amount'] or 0), 2))
                if due > 0:
                    cursor.execute("""
                        INSERT INTO payments (session_id, booking_id, amount, payment_type, payment_method, is_simulated, recorded_by)
                        VALUES (?, ?, ?, 'payment', ?, 0, ?)
                    """, (sess_id, sess['booking_id'], due, method, user['id']))
                    cursor.execute("""
                        UPDATE parking_sessions SET paid_amount = paid_amount + ?, payment_status = 'paid', payment_method = ?
                        WHERE id = ?
                    """, (due, method, sess_id))
                    db.commit()
                    log_audit_event(user['id'], user['username'], 'PAYMENT_COLLECTED', f"Collected pending {due} for session #{sess_id}", 'session', sess_id)
                    flash(f"Collected {due} for {sess['vehicle_plate']}.", 'success')

    # Actual revenue received (never counts unpaid estimates!)
    def _rev(where_sql):
        row = cursor.execute(
            f"SELECT COALESCE(SUM(CASE WHEN payment_type='payment' THEN amount ELSE 0 END), 0) as paid, "
            f"COALESCE(SUM(CASE WHEN payment_type='refund' THEN amount ELSE 0 END), 0) as refunds "
            f"FROM payments WHERE {where_sql}"
        ).fetchone()
        return round(row['paid'], 2), round(row['refunds'], 2)

    rev_today, ref_today = _rev("DATE(created_at) = DATE('now')")
    rev_week, _ = _rev("created_at >= DATE('now', '-7 days')")
    rev_month, _ = _rev("strftime('%Y-%m', created_at) = strftime('%Y-%m', 'now')")
    rev_year, _ = _rev("strftime('%Y', created_at) = strftime('%Y', 'now')")
    rev_total, ref_total = _rev("1=1")

    net_collected = round(rev_total - ref_total, 2)
    total_expenses = round(cursor.execute("SELECT COALESCE(SUM(amount), 0) as total FROM expenses").fetchone()['total'], 2)
    net_profit = round(net_collected - total_expenses, 2)

    estimated_total = round(cursor.execute("SELECT COALESCE(SUM(estimated_charge), 0) as t FROM parking_sessions").fetchone()['t'], 2)
    pending_total = round(cursor.execute("SELECT COALESCE(SUM(MAX(0, estimated_charge - paid_amount)), 0) as t FROM parking_sessions WHERE payment_status = 'pending'").fetchone()['t'], 2)

    floor_rev = cursor.execute("""
        SELECT ps.floor_name, COALESCE(SUM(s.paid_amount), 0) as rev, COUNT(s.id) as sessions
        FROM parking_slots ps
        LEFT JOIN parking_sessions s ON ps.id = s.slot_id
        GROUP BY ps.floor_number
        ORDER BY ps.floor_number ASC
    """).fetchall()

    vtype_rev = cursor.execute("""
        SELECT vehicle_type, COALESCE(SUM(paid_amount), 0) as rev, COUNT(id) as sessions
        FROM parking_sessions
        GROUP BY vehicle_type
        ORDER BY rev DESC
    """).fetchall()

    pending_sessions = cursor.execute("""
        SELECT s.*, ps.slot_code, ps.floor_name
        FROM parking_sessions s
        JOIN parking_slots ps ON s.slot_id = ps.id
        WHERE s.payment_status = 'pending' AND s.estimated_charge > s.paid_amount
        ORDER BY s.id DESC LIMIT 20
    """).fetchall()

    recent_expenses = cursor.execute("SELECT * FROM expenses ORDER BY id DESC LIMIT 20").fetchall()
    db.close()

    return render_template(
        'finance.html',
        rev_today=rev_today, rev_week=rev_week, rev_month=rev_month,
        rev_year=rev_year, rev_total=rev_total, ref_total=ref_total,
        net_collected=net_collected, total_expenses=total_expenses,
        net_profit=net_profit, estimated_total=estimated_total,
        pending_total=pending_total, floor_rev=floor_rev,
        vtype_rev=vtype_rev, pending_sessions=pending_sessions,
        recent_expenses=recent_expenses,
    )


@finance_bp.route('/pricing', methods=['GET', 'POST'])
@login_required
@role_required(TOP_MANAGEMENT_ROLES)
def pricing_config():
    user = get_current_user()
    db = get_db()
    cursor = db.cursor()

    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'update_rate':
            rule_id = request.form.get('rule_id')
            hourly = float(request.form.get('hourly_rate') or 0)
            daily = float(request.form.get('daily_rate') or 0)
            grace = int(request.form.get('grace_period_minutes') or 15)
            overtime = float(request.form.get('overtime_hourly_rate') or 0)
            peak_mult = float(request.form.get('peak_multiplier') or 1.0)
            vip_disc = float(request.form.get('vip_discount_percent') or 0)
            monthly = float(request.form.get('monthly_pass_rate') or 0)
            cursor.execute("""
                UPDATE pricing_rules
                SET hourly_rate = ?, daily_rate = ?, grace_period_minutes = ?,
                    overtime_hourly_rate = ?, peak_multiplier = ?,
                    vip_discount_percent = ?, monthly_pass_rate = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (hourly, daily, grace, overtime, peak_mult, vip_disc, monthly, rule_id))
            db.commit()
            log_audit_event(user['id'], user['username'], 'PRICING_UPDATED', f"Updated pricing rule #{rule_id}", 'pricing', rule_id)
            flash('Pricing rule updated.', 'success')
        elif action == 'toggle_peak':
            val = '1' if request.form.get('peak_enabled') == '1' else '0'
            cursor.execute("UPDATE system_settings SET value = ? WHERE key = 'peak_pricing_enabled'", (val,))
            db.commit()
            flash(f"Peak-hour pricing {'enabled' if val == '1' else 'disabled'}.", 'info')

    rules = cursor.execute("SELECT * FROM pricing_rules ORDER BY id ASC").fetchall()
    peak_row = cursor.execute("SELECT value FROM system_settings WHERE key = 'peak_pricing_enabled'").fetchone()
    peak_enabled = (peak_row['value'] == '1') if peak_row else False
    db.close()
    return render_template('pricing.html', rules=rules, peak_enabled=peak_enabled)
