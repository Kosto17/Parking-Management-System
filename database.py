import sqlite3
import os
from werkzeug.security import generate_password_hash

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'parking_system.db')

FLOOR_CONFIG = [
    (0, 'Ground Floor', [('A', 1), ('B', 11), ('C', 21)]),
    (1, 'First Floor',  [('D', 31), ('E', 41), ('F', 51)]),
    (2, 'Second Floor', [('G', 61), ('H', 71), ('I', 81)]),
]

ALL_ROLES = (
    'owner', 'general_manager', 'admin', 'parking_manager',
    'floor_supervisor', 'security_guard', 'technician',
    'cleaner', 'gate_operator', 'customer', 'developer',
    'staff', 'user'
)

SLOT_STATUSES = (
    'available', 'assigned', 'occupied', 'reserved', 'unavailable', 'maintenance'
)

def get_db():
    """Returns a SQLite connection with row factory enabled and foreign keys active."""
    conn = sqlite3.connect(DB_PATH, timeout=20.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def _table_exists(cursor, table_name):
    row = cursor.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,)
    ).fetchone()
    return row is not None


def _get_columns(cursor, table_name):
    return [r['name'] for r in cursor.execute(f"PRAGMA table_info({table_name})").fetchall()]


def init_db():
    """Initializes and migrates the database schema to Parking Management System 2 (3 floors, 90 slots)."""
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY,
        applied_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        description TEXT
    );
    """)
    conn.commit()

    v2_applied = cursor.execute(
        "SELECT 1 FROM schema_migrations WHERE version = 2"
    ).fetchone() is not None

    if not v2_applied:
        cursor.execute("PRAGMA foreign_keys = OFF;")
        cursor.execute("BEGIN IMMEDIATE;")
        try:
            # 1. Users table (preserve existing users + expand roles)
            if _table_exists(cursor, 'users'):
                cursor.execute("""
                CREATE TABLE users_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    full_name TEXT NOT NULL,
                    phone TEXT,
                    email TEXT,
                    role TEXT NOT NULL DEFAULT 'customer',
                    assigned_floor INTEGER NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    last_login DATETIME
                );
                """)
                cursor.execute("""
                    INSERT INTO users_new (id, username, password_hash, full_name, phone, role, is_active, created_at, last_login)
                    SELECT id, username, password_hash, full_name, phone,
                           CASE WHEN role = 'user' THEN 'customer' ELSE role END,
                           is_active, created_at, last_login
                    FROM users;
                """)
                cursor.execute("DROP TABLE users;")
                cursor.execute("ALTER TABLE users_new RENAME TO users;")
            else:
                cursor.execute("""
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    full_name TEXT NOT NULL,
                    phone TEXT,
                    email TEXT,
                    role TEXT NOT NULL DEFAULT 'customer',
                    assigned_floor INTEGER NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    last_login DATETIME
                );
                """)

            # 2. Parking Slots table (rebuild to support 90 slots, 3 floors, 9 sections, sensor vs reservation)
            old_slots_map = {}
            if _table_exists(cursor, 'parking_slots'):
                for row in cursor.execute("SELECT * FROM parking_slots").fetchall():
                    old_slots_map[row['id']] = dict(row)
                cursor.execute("DROP TABLE parking_slots;")

            cursor.execute("""
            CREATE TABLE parking_slots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slot_number INTEGER UNIQUE NOT NULL,
                slot_code TEXT UNIQUE NOT NULL,
                floor_number INTEGER NOT NULL DEFAULT 0,
                floor_name TEXT NOT NULL DEFAULT 'Ground Floor',
                section TEXT NOT NULL DEFAULT 'A',
                supported_vehicle_types TEXT NOT NULL DEFAULT 'All',
                distance_score INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL CHECK(status IN ('available', 'assigned', 'occupied', 'reserved', 'unavailable', 'maintenance')) DEFAULT 'available',
                reservation_status TEXT NOT NULL DEFAULT 'none',
                sensor_occupied INTEGER NOT NULL DEFAULT 0,
                current_session_id INTEGER NULL,
                current_booking_id INTEGER NULL,
                assigned_at DATETIME NULL,
                arrival_deadline DATETIME NULL,
                unavailable_reason TEXT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            """)

            # Populate all 90 predefined slots (3 floors x 3 sections x 10 slots)
            for floor_num, floor_name, sections in FLOOR_CONFIG:
                for section_letter, start_num in sections:
                    for offset in range(10):
                        num = start_num + offset
                        code = f"{section_letter}{offset + 1}"
                        if section_letter in ('A', 'D', 'G'):
                            supported = 'Two-Wheeler,Hatchback,Sedan,EV'
                        elif section_letter in ('C', 'F', 'I'):
                            supported = 'All'
                        else:
                            supported = 'Hatchback,Sedan,SUV,EV'

                        old = old_slots_map.get(num)
                        status = 'available'
                        cur_sess = None
                        reason = None
                        sensor_occ = 0
                        if old:
                            if old.get('status') == 'occupied' and old.get('current_session_id'):
                                status = 'occupied'
                                cur_sess = old.get('current_session_id')
                                sensor_occ = 1
                            elif old.get('status') == 'unavailable':
                                status = 'unavailable'
                                reason = old.get('unavailable_reason')

                        cursor.execute("""
                            INSERT INTO parking_slots (
                                id, slot_number, slot_code, floor_number, floor_name, section,
                                supported_vehicle_types, distance_score, status, sensor_occupied,
                                current_session_id, unavailable_reason
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (
                            num, num, code, floor_num, floor_name, section_letter,
                            supported, num, status, sensor_occ, cur_sess, reason
                        ))

            # 3. Parking Sessions table (preserve existing sessions + add billing, arrival tracking, photos)
            if _table_exists(cursor, 'parking_sessions'):
                cursor.execute("""
                CREATE TABLE parking_sessions_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    vehicle_plate TEXT NOT NULL COLLATE NOCASE,
                    vehicle_type TEXT NOT NULL DEFAULT 'Sedan',
                    customer_name TEXT NULL,
                    slot_id INTEGER NOT NULL,
                    booking_id INTEGER NULL,
                    user_id INTEGER NULL,
                    entry_by_user_id INTEGER NOT NULL,
                    exit_by_user_id INTEGER NULL,
                    entry_time DATETIME DEFAULT CURRENT_TIMESTAMP,
                    expected_departure DATETIME NULL,
                    exit_time DATETIME NULL,
                    duration_minutes INTEGER NULL,
                    booked_duration_minutes INTEGER NULL,
                    overtime_minutes INTEGER DEFAULT 0,
                    allocation_status TEXT NOT NULL DEFAULT 'arrived',
                    assigned_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    arrived_at DATETIME NULL,
                    arrival_deadline DATETIME NULL,
                    entry_photo TEXT NULL,
                    exit_photo TEXT NULL,
                    estimated_charge REAL DEFAULT 0.0,
                    paid_amount REAL DEFAULT 0.0,
                    refund_amount REAL DEFAULT 0.0,
                    payment_status TEXT NOT NULL DEFAULT 'pending',
                    payment_method TEXT NULL,
                    status TEXT NOT NULL CHECK(status IN ('active', 'completed', 'cancelled')) DEFAULT 'active',
                    notes TEXT NULL,
                    FOREIGN KEY (slot_id) REFERENCES parking_slots(id),
                    FOREIGN KEY (user_id) REFERENCES users(id),
                    FOREIGN KEY (entry_by_user_id) REFERENCES users(id),
                    FOREIGN KEY (exit_by_user_id) REFERENCES users(id)
                );
                """)
                cursor.execute("""
                    INSERT INTO parking_sessions_new (
                        id, vehicle_plate, vehicle_type, slot_id, user_id,
                        entry_by_user_id, exit_by_user_id, entry_time, exit_time,
                        duration_minutes, allocation_status, arrived_at, status, notes,
                        payment_status
                    )
                    SELECT id, vehicle_plate, vehicle_type, slot_id, user_id,
                           entry_by_user_id, exit_by_user_id, entry_time, exit_time,
                           duration_minutes,
                           CASE WHEN status = 'completed' THEN 'completed' ELSE 'arrived' END,
                           entry_time, status, notes,
                           CASE WHEN status = 'completed' THEN 'paid' ELSE 'pending' END
                    FROM parking_sessions;
                """)
                cursor.execute("DROP TABLE parking_sessions;")
                cursor.execute("ALTER TABLE parking_sessions_new RENAME TO parking_sessions;")
            else:
                cursor.execute("""
                CREATE TABLE parking_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    vehicle_plate TEXT NOT NULL COLLATE NOCASE,
                    vehicle_type TEXT NOT NULL DEFAULT 'Sedan',
                    customer_name TEXT NULL,
                    slot_id INTEGER NOT NULL,
                    booking_id INTEGER NULL,
                    user_id INTEGER NULL,
                    entry_by_user_id INTEGER NOT NULL,
                    exit_by_user_id INTEGER NULL,
                    entry_time DATETIME DEFAULT CURRENT_TIMESTAMP,
                    expected_departure DATETIME NULL,
                    exit_time DATETIME NULL,
                    duration_minutes INTEGER NULL,
                    booked_duration_minutes INTEGER NULL,
                    overtime_minutes INTEGER DEFAULT 0,
                    allocation_status TEXT NOT NULL DEFAULT 'arrived',
                    assigned_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    arrived_at DATETIME NULL,
                    arrival_deadline DATETIME NULL,
                    entry_photo TEXT NULL,
                    exit_photo TEXT NULL,
                    estimated_charge REAL DEFAULT 0.0,
                    paid_amount REAL DEFAULT 0.0,
                    refund_amount REAL DEFAULT 0.0,
                    payment_status TEXT NOT NULL DEFAULT 'pending',
                    payment_method TEXT NULL,
                    status TEXT NOT NULL CHECK(status IN ('active', 'completed', 'cancelled')) DEFAULT 'active',
                    notes TEXT NULL,
                    FOREIGN KEY (slot_id) REFERENCES parking_slots(id),
                    FOREIGN KEY (user_id) REFERENCES users(id),
                    FOREIGN KEY (entry_by_user_id) REFERENCES users(id),
                    FOREIGN KEY (exit_by_user_id) REFERENCES users(id)
                );
                """)

            # 4. Audit Logs (preserve existing, add target metadata)
            if not _table_exists(cursor, 'audit_logs'):
                cursor.execute("""
                CREATE TABLE audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NULL,
                    username TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    description TEXT NOT NULL,
                    target_type TEXT NULL,
                    target_id TEXT NULL,
                    ip_address TEXT NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                """)
            else:
                cols = _get_columns(cursor, 'audit_logs')
                if 'target_type' not in cols:
                    cursor.execute("ALTER TABLE audit_logs ADD COLUMN target_type TEXT NULL;")
                if 'target_id' not in cols:
                    cursor.execute("ALTER TABLE audit_logs ADD COLUMN target_id TEXT NULL;")

            # 5. Notifications (preserve existing, add role/user targeting)
            if not _table_exists(cursor, 'notifications'):
                cursor.execute("""
                CREATE TABLE notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    type TEXT NOT NULL DEFAULT 'info',
                    category TEXT NOT NULL DEFAULT 'system',
                    target_role TEXT NULL,
                    target_user_id INTEGER NULL,
                    action_url TEXT NULL,
                    is_read INTEGER NOT NULL DEFAULT 0,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                """)
            else:
                cols = _get_columns(cursor, 'notifications')
                if 'category' not in cols:
                    cursor.execute("ALTER TABLE notifications ADD COLUMN category TEXT NOT NULL DEFAULT 'system';")
                if 'target_role' not in cols:
                    cursor.execute("ALTER TABLE notifications ADD COLUMN target_role TEXT NULL;")
                if 'target_user_id' not in cols:
                    cursor.execute("ALTER TABLE notifications ADD COLUMN target_user_id INTEGER NULL;")
                if 'action_url' not in cols:
                    cursor.execute("ALTER TABLE notifications ADD COLUMN action_url TEXT NULL;")

            # 6. Password Resets
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS password_resets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                reset_code TEXT NOT NULL,
                expires_at DATETIME NOT NULL,
                used INTEGER NOT NULL DEFAULT 0,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            """)

            cursor.execute("""
            INSERT INTO schema_migrations (version, description)
            VALUES (2, 'Upgraded to Parking Management System 2: 3 floors, 90 slots, 9 sections, billing, RBAC')
            """)
            conn.commit()
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            cursor.execute("PRAGMA foreign_keys = ON;")

    # Create all Phase 2-6 tables idempotently
    _create_extended_tables(cursor)
    conn.commit()

    # Seed defaults (settings, pricing rules, lifts, cameras, users)
    _seed_defaults(cursor)
    conn.commit()
    conn.close()


def _create_extended_tables(cursor):
    """Creates tables for bookings, pricing, finance, employees, infra, incidents, and settings."""
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS system_settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        description TEXT NULL,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS pricing_rules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        vehicle_type TEXT UNIQUE NOT NULL,
        hourly_rate REAL NOT NULL DEFAULT 20.0,
        daily_rate REAL NOT NULL DEFAULT 150.0,
        grace_period_minutes INTEGER NOT NULL DEFAULT 15,
        overtime_hourly_rate REAL NOT NULL DEFAULT 30.0,
        peak_multiplier REAL NOT NULL DEFAULT 1.0,
        vip_discount_percent REAL NOT NULL DEFAULT 15.0,
        monthly_pass_rate REAL NOT NULL DEFAULT 2000.0,
        is_active INTEGER NOT NULL DEFAULT 1,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS bookings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        booking_code TEXT UNIQUE NOT NULL,
        qr_token TEXT UNIQUE NOT NULL,
        user_id INTEGER NULL,
        customer_name TEXT NOT NULL,
        customer_phone TEXT NULL,
        vehicle_plate TEXT NOT NULL COLLATE NOCASE,
        vehicle_type TEXT NOT NULL DEFAULT 'Sedan',
        slot_id INTEGER NOT NULL,
        floor_number INTEGER NOT NULL,
        section TEXT NOT NULL,
        start_time DATETIME NOT NULL,
        end_time DATETIME NOT NULL,
        duration_minutes INTEGER NOT NULL,
        estimated_charge REAL NOT NULL DEFAULT 0.0,
        paid_amount REAL NOT NULL DEFAULT 0.0,
        payment_status TEXT NOT NULL DEFAULT 'simulated_paid',
        status TEXT NOT NULL CHECK(status IN ('confirmed', 'checked_in', 'completed', 'cancelled', 'expired')) DEFAULT 'confirmed',
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id),
        FOREIGN KEY (slot_id) REFERENCES parking_slots(id)
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id INTEGER NULL,
        booking_id INTEGER NULL,
        amount REAL NOT NULL,
        payment_type TEXT NOT NULL CHECK(payment_type IN ('payment', 'refund')) DEFAULT 'payment',
        payment_method TEXT NOT NULL DEFAULT 'Cash',
        is_simulated INTEGER NOT NULL DEFAULT 0,
        reference_no TEXT NULL,
        recorded_by INTEGER NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (session_id) REFERENCES parking_sessions(id) ON DELETE SET NULL,
        FOREIGN KEY (booking_id) REFERENCES bookings(id) ON DELETE SET NULL
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL,
        description TEXT NOT NULL,
        amount REAL NOT NULL,
        expense_date DATE NOT NULL,
        recorded_by INTEGER NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS employees (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        emp_code TEXT UNIQUE NOT NULL,
        user_id INTEGER NULL,
        name TEXT NOT NULL,
        designation TEXT NOT NULL,
        department TEXT NOT NULL,
        phone TEXT NULL,
        email TEXT NULL,
        assigned_location TEXT NOT NULL DEFAULT 'Ground Floor',
        joining_date DATE NOT NULL,
        employment_status TEXT NOT NULL DEFAULT 'active',
        shift TEXT NOT NULL DEFAULT 'Morning',
        monthly_salary REAL NOT NULL DEFAULT 0.0,
        leave_balance INTEGER NOT NULL DEFAULT 12,
        performance_notes TEXT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS attendance (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        work_date DATE NOT NULL,
        shift TEXT NOT NULL,
        check_in DATETIME NULL,
        check_out DATETIME NULL,
        working_hours REAL DEFAULT 0.0,
        overtime_hours REAL DEFAULT 0.0,
        status TEXT NOT NULL CHECK(status IN ('present', 'late', 'absent', 'on_leave')) DEFAULT 'present',
        notes TEXT NULL,
        UNIQUE(employee_id, work_date),
        FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS leave_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        leave_type TEXT NOT NULL DEFAULT 'Casual',
        start_date DATE NOT NULL,
        end_date DATE NOT NULL,
        reason TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending', 'approved', 'rejected')) DEFAULT 'pending',
        reviewed_by INTEGER NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS staff_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        description TEXT NULL,
        task_type TEXT NOT NULL DEFAULT 'general',
        assigned_to_employee_id INTEGER NULL,
        floor_number INTEGER NULL,
        assigned_by INTEGER NULL,
        status TEXT NOT NULL CHECK(status IN ('pending', 'in_progress', 'completed', 'verified')) DEFAULT 'pending',
        verified_by INTEGER NULL,
        due_date DATETIME NULL,
        completed_at DATETIME NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (assigned_to_employee_id) REFERENCES employees(id) ON DELETE SET NULL
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS salary_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        month_year TEXT NOT NULL,
        base_salary REAL NOT NULL,
        overtime_pay REAL DEFAULT 0.0,
        deductions REAL DEFAULT 0.0,
        net_salary REAL NOT NULL,
        paid_status TEXT NOT NULL CHECK(paid_status IN ('pending', 'paid')) DEFAULT 'pending',
        paid_at DATETIME NULL,
        UNIQUE(employee_id, month_year),
        FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS lifts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        lift_code TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        serves_floors TEXT NOT NULL DEFAULT 'Ground, First, Second',
        status TEXT NOT NULL CHECK(status IN ('operational', 'maintenance', 'breakdown')) DEFAULT 'operational',
        current_floor INTEGER NOT NULL DEFAULT 0,
        assigned_technician_id INTEGER NULL,
        last_maintenance_date DATE NULL,
        notes TEXT NULL,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS cameras (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        camera_code TEXT UNIQUE NOT NULL,
        location TEXT NOT NULL,
        floor_number INTEGER NULL,
        status TEXT NOT NULL CHECK(status IN ('online', 'offline', 'maintenance')) DEFAULT 'online',
        stream_mode TEXT NOT NULL DEFAULT 'simulation',
        last_active DATETIME DEFAULT CURRENT_TIMESTAMP,
        assigned_technician_id INTEGER NULL,
        notes TEXT NULL
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS maintenance_tickets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        equipment_type TEXT NOT NULL,
        equipment_id TEXT NOT NULL,
        location TEXT NOT NULL,
        issue_description TEXT NOT NULL,
        priority TEXT NOT NULL CHECK(priority IN ('low', 'medium', 'high', 'critical')) DEFAULT 'medium',
        status TEXT NOT NULL CHECK(status IN ('open', 'in_progress', 'resolved')) DEFAULT 'open',
        reported_by INTEGER NULL,
        assigned_technician_id INTEGER NULL,
        repair_details TEXT NULL,
        repair_cost REAL DEFAULT 0.0,
        reported_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        completed_at DATETIME NULL
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS incidents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        incident_type TEXT NOT NULL,
        severity TEXT NOT NULL CHECK(severity IN ('low', 'medium', 'high', 'emergency')) DEFAULT 'medium',
        location TEXT NOT NULL,
        vehicle_plate TEXT NULL,
        description TEXT NOT NULL,
        photo_path TEXT NULL,
        reported_by INTEGER NULL,
        assigned_to_employee_id INTEGER NULL,
        status TEXT NOT NULL CHECK(status IN ('open', 'investigating', 'resolved')) DEFAULT 'open',
        resolution_notes TEXT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        resolved_at DATETIME NULL
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS restricted_vehicles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        vehicle_plate TEXT UNIQUE NOT NULL COLLATE NOCASE,
        reason TEXT NOT NULL,
        severity TEXT NOT NULL DEFAULT 'blocked',
        added_by INTEGER NULL,
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS hardware_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_type TEXT NOT NULL,
        source_id TEXT NOT NULL,
        event_name TEXT NOT NULL,
        payload TEXT NULL,
        is_simulated INTEGER NOT NULL DEFAULT 1,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );
    """)


def _seed_defaults(cursor):
    """Seeds default system settings, pricing rules, 2 lifts, 5 cameras, and core accounts."""
    default_settings = [
        ('hardware_mode', 'simulation', 'Operation mode: simulation or hardware'),
        ('arrival_timeout_seconds', '180', 'Seconds before assigned vehicle triggers Not Reached alert'),
        ('peak_pricing_enabled', '0', 'Enable peak-hour multiplier (0 or 1)'),
        ('gate_api_key', 'PMS2-GATE-KEY-2026', 'API key for Gate Scanner integration'),
        ('currency_symbol', '₹', 'Currency symbol for billing displays'),
    ]
    for k, v, desc in default_settings:
        cursor.execute(
            "INSERT OR IGNORE INTO system_settings (key, value, description) VALUES (?, ?, ?)",
            (k, v, desc)
        )

    default_rates = [
        ('Two-Wheeler', 15.0, 100.0, 15, 25.0, 1.25, 10.0, 1200.0),
        ('Hatchback',   30.0, 200.0, 15, 45.0, 1.25, 15.0, 2500.0),
        ('Sedan',       40.0, 260.0, 15, 60.0, 1.25, 15.0, 3000.0),
        ('Car',         40.0, 260.0, 15, 60.0, 1.25, 15.0, 3000.0),
        ('SUV',         50.0, 350.0, 15, 75.0, 1.25, 15.0, 3800.0),
        ('EV',          35.0, 220.0, 15, 50.0, 1.15, 20.0, 2600.0),
        ('Van/Truck',   70.0, 500.0, 15, 100.0, 1.30, 10.0, 5000.0),
    ]
    for r in default_rates:
        cursor.execute("""
            INSERT OR IGNORE INTO pricing_rules (
                vehicle_type, hourly_rate, daily_rate, grace_period_minutes,
                overtime_hourly_rate, peak_multiplier, vip_discount_percent, monthly_pass_rate
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, r)

    for code, name in [('LIFT-1', 'North Passenger Lift'), ('LIFT-2', 'South Passenger Lift')]:
        cursor.execute(
            "INSERT OR IGNORE INTO lifts (lift_code, name, status) VALUES (?, ?, 'operational')",
            (code, name)
        )

    default_cameras = [
        ('CAM-ENTRY', 'Entry Gate ANPR Camera', 0),
        ('CAM-EXIT',  'Exit Gate ANPR Camera', 0),
        ('CAM-F0',    'Ground Floor Overview Camera', 0),
        ('CAM-F1',    'First Floor Overview Camera', 1),
        ('CAM-F2',    'Second Floor Overview Camera', 2),
    ]
    for code, loc, fl in default_cameras:
        cursor.execute(
            "INSERT OR IGNORE INTO cameras (camera_code, location, floor_number, status, stream_mode) VALUES (?, ?, ?, 'online', 'simulation')",
            (code, loc, fl)
        )

    if not cursor.execute("SELECT id FROM users WHERE role = 'admin' LIMIT 1").fetchone():
        cursor.execute("""
            INSERT INTO users (username, password_hash, full_name, phone, role, is_active)
            VALUES (?, ?, ?, ?, 'admin', 1)
        """, ('admin', generate_password_hash("Admin@12345"), 'System Administrator', '+1-555-0199'))

    demo_users = [
        ('staff', 'Staff@12345', 'Operations Staff', '+1-555-0144', 'parking_manager'),
        ('john_doe', 'User@12345', 'John Doe (Customer)', '+1-555-0188', 'customer'),
    ]
    for uname, pwd, fname, ph, role in demo_users:
        if not cursor.execute("SELECT id FROM users WHERE username = ? COLLATE NOCASE", (uname,)).fetchone():
            cursor.execute("""
                INSERT INTO users (username, password_hash, full_name, phone, role, is_active)
                VALUES (?, ?, ?, ?, ?, 1)
            """, (uname, generate_password_hash(pwd), fname, ph, role))


if __name__ == '__main__':
    init_db()
    print("Database migrated/initialized successfully with 3 floors, 9 sections, and 90 slots.")
