import sqlite3
import os
from werkzeug.security import generate_password_hash

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'parking_system.db')

def get_db():
    """Returns a SQLite connection with row factory enabled and foreign keys active."""
    conn = sqlite3.connect(DB_PATH, timeout=20.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn

def init_db():
    """Initializes the database schema and ensures 50 predefined slots and initial seed users exist."""
    conn = get_db()
    cursor = conn.cursor()

    # 1. Users Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL COLLATE NOCASE,
        password_hash TEXT NOT NULL,
        full_name TEXT NOT NULL,
        phone TEXT,
        role TEXT NOT NULL CHECK(role IN ('admin', 'staff', 'user')) DEFAULT 'user',
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        last_login DATETIME
    );
    """)

    # 2. Parking Slots Table (Predefined 50 slots)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS parking_slots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        slot_number INTEGER UNIQUE NOT NULL,
        slot_code TEXT UNIQUE NOT NULL,
        zone TEXT NOT NULL DEFAULT 'A',
        status TEXT NOT NULL CHECK(status IN ('available', 'occupied', 'unavailable')) DEFAULT 'available',
        current_session_id INTEGER NULL,
        unavailable_reason TEXT NULL,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (current_session_id) REFERENCES parking_sessions(id) ON DELETE SET NULL
    );
    """)

    # 3. Parking Sessions Table (Vehicle Entry & Exit)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS parking_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        vehicle_plate TEXT NOT NULL COLLATE NOCASE,
        vehicle_type TEXT NOT NULL DEFAULT 'Car',
        slot_id INTEGER NOT NULL,
        user_id INTEGER NULL,
        entry_by_user_id INTEGER NOT NULL,
        exit_by_user_id INTEGER NULL,
        entry_time DATETIME DEFAULT CURRENT_TIMESTAMP,
        exit_time DATETIME NULL,
        duration_minutes INTEGER NULL,
        status TEXT NOT NULL CHECK(status IN ('active', 'completed')) DEFAULT 'active',
        notes TEXT NULL,
        FOREIGN KEY (slot_id) REFERENCES parking_slots(id),
        FOREIGN KEY (user_id) REFERENCES users(id),
        FOREIGN KEY (entry_by_user_id) REFERENCES users(id),
        FOREIGN KEY (exit_by_user_id) REFERENCES users(id)
    );
    """)

    # 4. Audit Logs Table (Security and Account events only)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS audit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NULL,
        username TEXT NOT NULL,
        event_type TEXT NOT NULL,
        description TEXT NOT NULL,
        ip_address TEXT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
    );
    """)

    # 5. Notifications Table (Admin alerts, new user registrations)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        message TEXT NOT NULL,
        type TEXT NOT NULL DEFAULT 'info',
        is_read INTEGER NOT NULL DEFAULT 0,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # 6. Password Reset Tokens Table (Secure password reset)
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

    conn.commit()

    # Automatically populate exactly 50 parking slots if they do not exist
    cursor.execute("SELECT COUNT(*) as count FROM parking_slots;")
    slot_count = cursor.fetchone()['count']
    if slot_count < 50:
        # Create slots 1 to 50: Zones A (1-10), B (11-20), C (21-30), D (31-40), E (41-50)
        zones = ['A', 'B', 'C', 'D', 'E']
        for num in range(1, 51):
            cursor.execute("SELECT id FROM parking_slots WHERE slot_number = ?", (num,))
            if not cursor.fetchone():
                zone_idx = (num - 1) // 10
                zone_char = zones[min(zone_idx, 4)]
                slot_code = f"Slot-{num:02d}"
                cursor.execute("""
                    INSERT INTO parking_slots (slot_number, slot_code, zone, status)
                    VALUES (?, ?, ?, 'available')
                """, (num, slot_code, zone_char))
        conn.commit()

    # Seed initial Admin user if no admin exists
    cursor.execute("SELECT id FROM users WHERE role = 'admin' LIMIT 1;")
    admin_exists = cursor.fetchone()
    if not admin_exists:
        default_admin_hash = generate_password_hash("Admin@12345")
        cursor.execute("""
            INSERT INTO users (username, password_hash, full_name, phone, role, is_active)
            VALUES (?, ?, ?, ?, 'admin', 1)
        """, ('admin', default_admin_hash, 'System Administrator', '+1-555-0199'))
        admin_id = cursor.lastrowid
        cursor.execute("""
            INSERT INTO audit_logs (user_id, username, event_type, description)
            VALUES (?, 'system', 'ADMIN_SETUP', 'Initial administrator account auto-seeded safely')
        """, (admin_id,))
        cursor.execute("""
            INSERT INTO notifications (title, message, type)
            VALUES ('Welcome to Parking Pro', 'System initialized with 50 predefined parking slots. Admin account ready.', 'success')
        """)
        conn.commit()

    # Seed demo Staff and Parker user for convenient immediate evaluation across all roles
    cursor.execute("SELECT id FROM users WHERE username = 'staff' LIMIT 1;")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO users (username, password_hash, full_name, phone, role, is_active)
            VALUES (?, ?, ?, ?, 'staff', 1)
        """, ('staff', generate_password_hash("Staff@12345"), 'Operations Staff', '+1-555-0144'))

    cursor.execute("SELECT id FROM users WHERE username = 'john_doe' LIMIT 1;")
    if not cursor.fetchone():
        cursor.execute("""
            INSERT INTO users (username, password_hash, full_name, phone, role, is_active)
            VALUES (?, ?, ?, ?, 'user', 1)
        """, ('john_doe', generate_password_hash("User@12345"), 'John Doe (Parker)', '+1-555-0188'))

    conn.commit()
    conn.close()

if __name__ == '__main__':
    init_db()
    print("Database initialized successfully with 50 predefined slots and secure seed accounts.")
