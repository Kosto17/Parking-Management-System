import unittest
import os
import threading
from datetime import datetime, timedelta
from app import app
from database import get_db, init_db
from services.allocator import (
    allocate_slot_atomic, confirm_slot_arrival,
    check_not_reached_vehicles, complete_vehicle_exit
)
from services.backup import create_db_backup, restore_db_backup
from services.ml_predictor import predict_hourly_occupancy


class TestParkingManagementSystem2(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        self.client = app.test_client()
        with app.app_context():
            init_db()

    def test_01_ninety_slots_three_floors_nine_sections(self):
        """1,2,3: Verify 90 unique slots across 3 floors x 3 sections x 10 slots."""
        db = get_db()
        slots = db.execute("SELECT * FROM parking_slots ORDER BY slot_number").fetchall()
        self.assertEqual(len(slots), 90)
        codes = {s['slot_code'] for s in slots}
        self.assertEqual(len(codes), 90)

        floors = db.execute("SELECT floor_name, COUNT(*) as c FROM parking_slots GROUP BY floor_number").fetchall()
        self.assertEqual(len(floors), 3)
        for f in floors:
            self.assertEqual(f['c'], 30)

        sections = db.execute("SELECT section, COUNT(*) as c FROM parking_slots GROUP BY section").fetchall()
        self.assertEqual(len(sections), 9)
        for sec in sections:
            self.assertEqual(sec['c'], 10)
        db.close()

    def test_02_floor_and_section_filtering(self):
        """4: Verify floor-wise and section-wise filtering."""
        self.client.post('/login', data={'username': 'admin', 'password': 'Admin@12345'})
        res = self.client.get('/slots?floor=1&section=E')
        self.assertEqual(res.status_code, 200)
        self.assertIn(b'E1', res.data)
        self.assertIn(b'E10', res.data)
        self.assertNotIn(b'A1', res.data)

    def test_03_gate_allocation_locking_and_double_booking_prevention(self):
        """5,6,7,8,9,12,13: Gate allocation, immediate locking, double-booking prevention, arrival, exit & billing."""
        plate1 = f"DL01{os.urandom(2).hex().upper()}"
        ok1, r1 = allocate_slot_atomic(plate1, 'Sedan', entry_by_user_id=1, immediate_occupy=False)
        self.assertTrue(ok1, r1)
        self.assertEqual(r1['slot_status'], 'assigned')

        # Attempt to book the exact same locked slot via online booking / another gate request
        plate2 = f"MH12{os.urandom(2).hex().upper()}"
        ok2, r2 = allocate_slot_atomic(plate2, 'Sedan', entry_by_user_id=1, specific_slot_id=r1['slot_id'])
        self.assertFalse(ok2)
        self.assertIn('cannot be assigned', r2['error'])

        # Confirm sensor arrival -> occupied
        ok_arr, _ = confirm_slot_arrival(r1['session_id'], is_simulated=True)
        self.assertTrue(ok_arr)
        db = get_db()
        slot_row = db.execute("SELECT status, sensor_occupied FROM parking_slots WHERE id = ?", (r1['slot_id'],)).fetchone()
        self.assertEqual(slot_row['status'], 'occupied')
        self.assertEqual(slot_row['sensor_occupied'], 1)
        db.close()

        # Exit & release
        ok_ex, ex_res = complete_vehicle_exit(r1['session_id'], exit_by_user_id=1, payment_method='UPI', payment_received=True)
        self.assertTrue(ok_ex)
        self.assertEqual(ex_res['payment_status'], 'paid')
        db = get_db()
        slot_after = db.execute("SELECT status, sensor_occupied FROM parking_slots WHERE id = ?", (r1['slot_id'],)).fetchone()
        self.assertEqual(slot_after['status'], 'available')
        self.assertEqual(slot_after['sensor_occupied'], 0)
        db.close()

    def test_04_simultaneous_allocation_concurrency(self):
        """Verify simultaneous threads never receive the same slot."""
        results = []
        lock = threading.Lock()

        def worker(idx):
            plate = f"SIM{idx}{os.urandom(2).hex().upper()}"
            ok, res = allocate_slot_atomic(plate, 'Sedan', entry_by_user_id=1, immediate_occupy=False)
            with lock:
                results.append((ok, res))

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assigned_slots = [r['slot_id'] for ok, r in results if ok]
        self.assertEqual(len(assigned_slots), 5)
        self.assertEqual(len(set(assigned_slots)), 5, "Concurrent allocation must never assign duplicate slots!")

        # Cleanup
        for ok, r in results:
            if ok:
                complete_vehicle_exit(r['session_id'], 1)

    def test_05_not_reached_vehicle_alert_and_security_action(self):
        """10,11: Overdue assigned vehicle triggers not_reached alert & security notification."""
        plate = f"NR{os.urandom(2).hex().upper()}"
        ok, res = allocate_slot_atomic(plate, 'Hatchback', entry_by_user_id=1, immediate_occupy=False)
        self.assertTrue(ok)

        # Force arrival_deadline into the past
        past_str = (datetime.now() - timedelta(minutes=10)).strftime('%Y-%m-%d %H:%M:%S')
        db = get_db()
        db.execute("UPDATE parking_sessions SET arrival_deadline = ? WHERE id = ?", (past_str, res['session_id']))
        db.commit()
        db.close()

        flagged = check_not_reached_vehicles()
        self.assertGreaterEqual(flagged, 1)

        db = get_db()
        sess = db.execute("SELECT allocation_status FROM parking_sessions WHERE id = ?", (res['session_id'],)).fetchone()
        self.assertEqual(sess['allocation_status'], 'not_reached')
        db.close()

        # Cleanup
        complete_vehicle_exit(res['session_id'], 1)

    def test_06_rbac_salary_and_admin_isolation(self):
        """14,15: Customer and non-authorized staff cannot access restricted modules or salaries."""
        self.client.post('/login', data={'username': 'john_doe', 'password': 'User@12345'})
        self.assertIn(b'Access denied', self.client.get('/users', follow_redirects=True).data)
        self.assertIn(b'Access denied', self.client.get('/employees', follow_redirects=True).data)
        self.assertIn(b'Access denied', self.client.get('/finance', follow_redirects=True).data)
        self.assertIn(b'Access denied', self.client.get('/audit-logs', follow_redirects=True).data)

    def test_07_blacklist_blocks_auto_allocation(self):
        """Verify restricted vehicle plate blocks gate auto-allocation."""
        plate = f"BLK{os.urandom(2).hex().upper()}"
        db = get_db()
        db.execute("INSERT OR IGNORE INTO restricted_vehicles (vehicle_plate, reason, is_active) VALUES (?, 'Unpaid Fines', 1)", (plate,))
        db.commit()
        db.close()

        ok, res = allocate_slot_atomic(plate, 'Sedan', entry_by_user_id=1)
        self.assertFalse(ok)
        self.assertTrue(res.get('blacklisted'))

    def test_08_ml_prediction_and_db_backup_restore(self):
        """18: Verify ML occupancy predictor and SQLite backup/restore."""
        pred = predict_hourly_occupancy()
        self.assertEqual(len(pred['hourly']), 24)

        fname, path = create_db_backup('test_suite')
        self.assertTrue(os.path.exists(path))
        ok, _ = restore_db_backup(fname)
        self.assertTrue(ok)


if __name__ == '__main__':
    unittest.main()
