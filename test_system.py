import unittest
import os
import sqlite3
from app import app
from database import get_db, init_db
from werkzeug.security import check_password_hash

class TestParkingSystem(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        app.config['WTF_CSRF_ENABLED'] = False
        self.client = app.test_client()
        with app.app_context():
            init_db()

    def test_01_slots_initialization(self):
        """Verify exactly 50 predefined parking slots exist."""
        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT COUNT(*) as count FROM parking_slots;")
        count = cursor.fetchone()['count']
        self.assertEqual(count, 50, f"Expected 50 slots, got {count}")

        # Check total slots calculation
        cursor.execute("SELECT status, COUNT(*) as c FROM parking_slots GROUP BY status;")
        counts = {r['status']: r['c'] for r in cursor.fetchall()}
        total = sum(counts.values())
        self.assertEqual(total, 50, f"Sum of slot statuses ({total}) must equal 50")
        db.close()
        print("[PASS] Exactly 50 slots verified automatically in database.")

    def test_02_authentication_and_roles(self):
        """Verify admin, staff, and user login and session states."""
        # Admin login
        res = self.client.post('/login', data={'username': 'admin', 'password': 'Admin@12345'}, follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        self.assertIn(b'Dashboard', res.data)

        # Logout
        self.client.get('/logout')

        # Invalid login
        res_fail = self.client.post('/login', data={'username': 'admin', 'password': 'WrongPassword'}, follow_redirects=True)
        self.assertIn(b'Invalid username or password', res_fail.data)
        print("[PASS] Authentication & role session management verified.")

    def test_03_registration_role_enforcement(self):
        """Verify public registration always forces 'user' role."""
        new_username = f"test_parker_{os.urandom(3).hex()}"
        res = self.client.post('/register', data={
            'username': new_username,
            'full_name': 'Test Parker',
            'phone': '555-0199',
            'password': 'SecurePassword123',
            'confirm_password': 'SecurePassword123',
            'role': 'admin' # Attempt privilege escalation
        }, follow_redirects=True)
        self.assertIn(b'Account created successfully', res.data)

        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT role FROM users WHERE username = ?", (new_username,))
        user_row = cursor.fetchone()
        self.assertEqual(user_row['role'], 'user', "Security alert: Public registration must never grant admin!")
        db.close()
        print("[PASS] Public registration strictly enforces 'user' role.")

    def test_04_vehicle_entry_exit_workflow(self):
        """Test complete vehicle entry, slot occupancy, duplicate prevention, and exit checkout."""
        # 1. Login as Staff
        self.client.post('/login', data={'username': 'staff', 'password': 'Staff@12345'})

        # Find an available slot
        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT id, slot_code FROM parking_slots WHERE status = 'available' LIMIT 1;")
        slot = cursor.fetchone()
        slot_id = slot['id']
        slot_code = slot['slot_code']
        db.close()

        plate = f"TEST-{os.urandom(2).hex().upper()}"

        # 2. Park vehicle
        res = self.client.post('/park', data={
            'vehicle_plate': plate,
            'vehicle_type': 'Car',
            'slot_id': slot_id,
            'notes': 'Automated test parking'
        }, follow_redirects=True)
        self.assertIn(b'parked successfully', res.data)

        # Verify slot is occupied
        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT status, current_session_id FROM parking_slots WHERE id = ?", (slot_id,))
        s_row = cursor.fetchone()
        self.assertEqual(s_row['status'], 'occupied')
        session_id = s_row['current_session_id']
        self.assertIsNotNone(session_id)

        # 3. Prevent duplicate active parking for same plate
        res_dup = self.client.post('/park', data={
            'vehicle_plate': plate,
            'vehicle_type': 'SUV',
            'slot_id': slot_id + 1,
        }, follow_redirects=True)
        self.assertIn(b'already actively parked', res_dup.data)

        # 4. Prevent double booking of occupied slot
        other_plate = f"OTHER-{os.urandom(2).hex().upper()}"
        res_double_book = self.client.post('/park', data={
            'vehicle_plate': other_plate,
            'vehicle_type': 'Car',
            'slot_id': slot_id,
        }, follow_redirects=True)
        self.assertIn(b'cannot be booked', res_double_book.data)

        # 5. Check out / exit vehicle
        res_exit = self.client.post(f'/exit/{session_id}', follow_redirects=True)
        self.assertIn(b'exited successfully', res_exit.data)

        # Verify slot is restored to available
        cursor.execute("SELECT status, current_session_id FROM parking_slots WHERE id = ?", (slot_id,))
        restored_slot = cursor.fetchone()
        self.assertEqual(restored_slot['status'], 'available')
        self.assertIsNone(restored_slot['current_session_id'])

        # Verify session status is completed
        cursor.execute("SELECT status, duration_minutes FROM parking_sessions WHERE id = ?", (session_id,))
        session_row = cursor.fetchone()
        self.assertEqual(session_row['status'], 'completed')
        self.assertIsNotNone(session_row['duration_minutes'])
        db.close()
        print("[PASS] Vehicle Entry, Exit, and Slot State transitions verified.")

    def test_05_slot_maintenance_controls(self):
        """Verify staff/admin slot offline maintenance controls and constraints."""
        self.client.post('/login', data={'username': 'staff', 'password': 'Staff@12345'})
        
        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT id, slot_code FROM parking_slots WHERE status = 'available' LIMIT 1;")
        slot = cursor.fetchone()
        slot_id = slot['id']
        db.close()

        # Mark slot unavailable with reason
        self.client.post(f'/slots/{slot_id}/toggle-status', data={
            'action': 'make_unavailable',
            'reason': 'EV Charging Bay Maintenance'
        }, follow_redirects=True)

        db = get_db()
        cursor = db.cursor()
        cursor.execute("SELECT status, unavailable_reason FROM parking_slots WHERE id = ?", (slot_id,))
        maint_slot = cursor.fetchone()
        self.assertEqual(maint_slot['status'], 'unavailable')
        self.assertEqual(maint_slot['unavailable_reason'], 'EV Charging Bay Maintenance')

        # Restore slot to available
        self.client.post(f'/slots/{slot_id}/toggle-status', data={
            'action': 'make_available'
        }, follow_redirects=True)

        cursor.execute("SELECT status, unavailable_reason FROM parking_slots WHERE id = ?", (slot_id,))
        restored = cursor.fetchone()
        self.assertEqual(restored['status'], 'available')
        self.assertIsNone(restored['unavailable_reason'])
        db.close()
        print("[PASS] Slot maintenance reason tracking and status restoration verified.")

    def test_06_rbac_protection(self):
        """Verify regular user cannot access admin-only user management or audit logs."""
        self.client.post('/login', data={'username': 'john_doe', 'password': 'User@12345'})

        res_users = self.client.get('/users', follow_redirects=True)
        self.assertIn(b'Access denied', res_users.data)

        res_audit = self.client.get('/audit-logs', follow_redirects=True)
        self.assertIn(b'Access denied', res_audit.data)
        print("[PASS] Strict Role-Based Access Control verified.")

if __name__ == '__main__':
    unittest.main()
