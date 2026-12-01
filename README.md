# 🅿️ Parking Management System 2

A modern, smart, multi-floor **Parking Management System 2** built with Python (Flask), SQLite (WAL mode & atomic transactions), Tailwind CSS, and Progressive Web App (PWA) support.

---

## 🌟 Major Upgrades in Version 2

### 1. Multi-Floor Architecture (3 Floors • 9 Sections • 90 Slots)
| Floor | Section A/D/G | Section B/E/H | Section C/F/I | Total |
|---|---|---|---|---|
| **Ground Floor** | `A1`–`A10` | `B1`–`B10` | `C1`–`C10` | 30 |
| **First Floor** | `D1`–`D10` | `E1`–`E10` | `F1`–`F10` | 30 |
| **Second Floor** | `G1`–`G10` | `H1`–`H10` | `I1`–`I10` | 30 |

* Interactive slot detail slide-over panel with vehicle, billing, reservation, sensor status, and slot history.
* Visual distinction for `Available`, `Assigned`, `Occupied`, `Reserved`, `Maintenance`, and `Unavailable` bays.

### 2. Smart Entry Gate, Atomic Slot Allocation & Arrival Monitoring
* **Walk-In Gate Operations (`/gate`)**: No customer app required. Recognizes/enters plate, checks restricted-vehicle blacklist, selects the optimal bay by distance and vehicle type, and locks the slot atomically using `BEGIN IMMEDIATE` transactions.
* **Double-Booking Prevention**: Both the Gate Scanner API (`/api/gate/scan`) and Customer Booking Portal (`/book`) share the same centralized `services/allocator.py` engine.
* **Assigned Vehicle Not Reached Alerts**: Tracks arrival deadlines (`arrival_timeout_seconds`) and alerts security guards & supervisors if a vehicle does not reach its assigned bay, without prematurely releasing the slot.

### 3. Role-Based Access Control (11 Stakeholders)
Supports: `owner`, `general_manager`, `admin`, `parking_manager`, `floor_supervisor`, `security_guard`, `technician`, `cleaner`, `gate_operator`, `customer`, and `developer`.

### 4. Operations, Staff & Infrastructure Modules
* **Employee & Payroll (`/employees`)**: Shifts (Morning/Evening/Night), daily attendance, overtime, leave approval, and salary management (strictly restricted to Owner, General Manager, and Admin).
* **Facility Infrastructure**: 2 Lifts (`/lifts`), 5 CCTV Cameras (`/cameras`), Cleaning Tasks across 3 floors (`/cleaning`), Security Operations (`/security`), and Centralized Maintenance Tickets (`/maintenance`).
* **Emergency & Blacklist (`/incidents`, `/blacklist`)**: Incident reporting, emergency alerts, and restricted-vehicle entry blocking.

### 5. Finance, Configurable Pricing, ML & Backups
* **Finance (`/finance`, `/pricing`)**: Configurable rates per vehicle type, actual revenue received vs. estimated charges, expenses, and Net Profit/Loss (`Actual Revenue - Expenses`).
* **ML Occupancy Prediction (`/api/ml/occupancy-prediction`)**: Hourly occupancy forecast based on historical session patterns (`services/ml_predictor.py`).
* **Database Backups (`/backups`)**: Safe online SQLite snapshots and restore (`services/backup.py`).

---

## 🛠️ Technologies Used
* **Backend:** Python, Flask, Werkzeug, Gunicorn
* **Database:** SQLite (WAL mode, `BEGIN IMMEDIATE` atomic locking, zero-data-loss migrations)
* **Frontend:** HTML5, Tailwind CSS, Lucide Icons, Vanilla JS, PWA (`manifest.json`, `sw.js`)

---

## 💻 Installation & Running Locally

```bash
git clone https://github.com/Kosto17/parking-management-system.git
cd parking-management-system
pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000` in your browser.

---

## 🧪 Demo / Simulation Mode vs. Hardware Integration

The system defaults to **Simulation / Demo Mode** (`system_settings.hardware_mode = 'simulation'`):
* **Simulated:** ANPR/OCR plate capture, bay occupancy sensors, lift status updates, CCTV stream previews, and online customer payments (clearly labelled `Simulated`).
* **For Real Hardware Integration:** Configure `hardware_mode = 'hardware'` in `/backups`, connect IP/RTSP cameras + OpenCV/Tesseract OCR to `/api/gate/scan`, connect IoT bay sensors to `/sessions/<id>/confirm-arrival`, and add live payment gateway/SMS credentials via environment variables.

---

## ✅ Automated Testing

```bash
python test_system.py
```

Covers 90-slot initialization, floor/section filtering, atomic gate allocation, concurrent double-booking prevention, arrival & not-reached alerts, RBAC/salary isolation, blacklist blocking, ML prediction, and database backup/restore.
