from datetime import datetime
from database import get_db


def predict_hourly_occupancy():
    """
    Predicts expected occupancy across the 90-slot facility by hour of day (0-23)
    using historical parking_sessions arrival/departure patterns and weighted moving regression.
    """
    db = get_db()
    rows = db.execute(
        "SELECT entry_time, duration_minutes FROM parking_sessions WHERE entry_time IS NOT NULL"
    ).fetchall()
    current_occ = db.execute(
        "SELECT COUNT(*) as c FROM parking_slots WHERE status IN ('occupied', 'assigned', 'reserved')"
    ).fetchone()['c']
    db.close()

    hour_counts = [0.0] * 24
    valid_records = 0

    for r in rows:
        try:
            dt = datetime.strptime(str(r['entry_time'])[:19], '%Y-%m-%d %H:%M:%S')
            dur_hrs = max(1, min(8, int((r['duration_minutes'] or 120) / 60)))
            for offset in range(dur_hrs):
                h = (dt.hour + offset) % 24
                hour_counts[h] += 1.0
            valid_records += 1
        except Exception:
            continue

    total_slots = 90
    if valid_records < 5:
        # Insufficient historical volume: blend sparse real records with standard facility curve
        baseline = [
            10, 8, 6, 6, 8, 12, 22, 38, 58, 72, 78, 74,
            68, 65, 62, 66, 74, 82, 76, 64, 48, 34, 22, 14
        ]
        predictions = []
        for h in range(24):
            blended = round(min(total_slots, baseline[h] + hour_counts[h] * 2), 1)
            predictions.append({'hour': f"{h:02d}:00", 'predicted_slots': blended, 'pct': round((blended / total_slots) * 100, 1)})
        peak = max(predictions, key=lambda x: x['predicted_slots'])
        return {
            'mode': 'hybrid_baseline',
            'records_analyzed': valid_records,
            'current_occupied': current_occ,
            'peak_hour': peak['hour'],
            'peak_predicted_pct': peak['pct'],
            'hourly': predictions,
        }

    # Normalize historical density & smooth with neighbor regression
    max_val = max(hour_counts) or 1.0
    predictions = []
    for h in range(24):
        prev_h = hour_counts[(h - 1) % 24]
        next_h = hour_counts[(h + 1) % 24]
        smoothed = (0.2 * prev_h) + (0.6 * hour_counts[h]) + (0.2 * next_h)
        est_slots = round(min(total_slots, max(current_occ * 0.3, (smoothed / max_val) * total_slots * 0.85)), 1)
        predictions.append({'hour': f"{h:02d}:00", 'predicted_slots': est_slots, 'pct': round((est_slots / total_slots) * 100, 1)})

    peak = max(predictions, key=lambda x: x['predicted_slots'])
    return {
        'mode': 'historical_regression',
        'records_analyzed': valid_records,
        'current_occupied': current_occ,
        'peak_hour': peak['hour'],
        'peak_predicted_pct': peak['pct'],
        'hourly': predictions,
    }
