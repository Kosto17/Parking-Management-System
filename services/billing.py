import math
from datetime import datetime
from database import get_db


def get_pricing_rule(cursor, vehicle_type):
    """Fetches active pricing rule for vehicle_type, falling back to Sedan."""
    row = cursor.execute(
        "SELECT * FROM pricing_rules WHERE vehicle_type = ? AND is_active = 1",
        (vehicle_type,)
    ).fetchone()
    if not row:
        row = cursor.execute(
            "SELECT * FROM pricing_rules WHERE vehicle_type = 'Sedan' LIMIT 1"
        ).fetchone()
    return dict(row) if row else {
        'hourly_rate': 40.0,
        'daily_rate': 260.0,
        'grace_period_minutes': 15,
        'overtime_hourly_rate': 60.0,
        'peak_multiplier': 1.0,
        'vip_discount_percent': 15.0,
    }


def is_peak_pricing_active(cursor):
    row = cursor.execute("SELECT value FROM system_settings WHERE key = 'peak_pricing_enabled'").fetchone()
    if not row or row['value'] != '1':
        return False
    hour = datetime.now().hour
    return (9 <= hour <= 11) or (17 <= hour <= 20)


def calculate_parking_charge(cursor, vehicle_type, duration_minutes, booked_minutes=None, is_vip=False):
    """
    Calculates parking charge and overtime using configurable pricing_rules.
    Returns dict: {estimated_charge, overtime_minutes, base_charge, overtime_charge, discount_applied}
    """
    rule = get_pricing_rule(cursor, vehicle_type)
    grace = rule['grace_period_minutes']
    hourly = rule['hourly_rate']
    daily = rule['daily_rate']
    overtime_rate = rule['overtime_hourly_rate']
    peak_mult = rule['peak_multiplier'] if is_peak_pricing_active(cursor) else 1.0

    if duration_minutes <= grace:
        return {
            'estimated_charge': 0.0,
            'overtime_minutes': 0,
            'base_charge': 0.0,
            'overtime_charge': 0.0,
            'discount_applied': 0.0,
        }

    overtime_minutes = 0
    if booked_minutes and duration_minutes > (booked_minutes + grace):
        overtime_minutes = duration_minutes - booked_minutes
        normal_minutes = booked_minutes
    else:
        normal_minutes = duration_minutes

    # Compute base charge (use daily rate cap per 24h block if cheaper)
    days = normal_minutes // (24 * 60)
    rem_mins = normal_minutes % (24 * 60)
    rem_hours = max(1, math.ceil(rem_mins / 60.0)) if rem_mins > 0 else 0
    rem_charge = min(rem_hours * hourly, daily) if rem_hours > 0 else 0.0
    base_charge = (days * daily) + rem_charge

    # Overtime charge
    overtime_charge = 0.0
    if overtime_minutes > 0:
        ot_hours = math.ceil(overtime_minutes / 60.0)
        overtime_charge = ot_hours * overtime_rate

    subtotal = (base_charge + overtime_charge) * peak_mult
    discount_applied = 0.0
    if is_vip and rule['vip_discount_percent'] > 0:
        discount_applied = round(subtotal * (rule['vip_discount_percent'] / 100.0), 2)

    total = round(max(0.0, subtotal - discount_applied), 2)
    return {
        'estimated_charge': total,
        'overtime_minutes': overtime_minutes,
        'base_charge': round(base_charge, 2),
        'overtime_charge': round(overtime_charge, 2),
        'discount_applied': discount_applied,
    }
