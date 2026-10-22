# 🅿️ ParkingPro — Mobile-First Parking Management System

A complete, modern, mobile-first **Parking Management System** designed primarily for smartphones while working seamlessly on tablets, laptops, and desktops. Built with Python (Flask), SQLite, responsive Tailwind CSS, Lucide icons, and full Progressive Web App (PWA) support.

[![Live Web App](https://img.shields.io/badge/Platform-Web%20%7C%20PWA%20%7C%20Desktop-blue)](https://github.com/Kosto17/parking-management-system)
[![Python](https://img.shields.io/badge/Python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.14-success)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Backend-Flask%203.x-lightgrey)](https://flask.palletsprojects.com/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## 🌟 Key Features

### 1. Exactly 50 Predefined Parking Slots
- **Predefined Bays:** Automatically initialized on startup (`Slot-01` to `Slot-50` across Zones A, B, C, D, and E).
- **Accurate Counting:** Dashboard strictly ensures `Available + Occupied + Unavailable = 50`.
- **Accessible Color Indicators:** 
  - 🟢 **Available (Free):** Ready for parking with 1-tap booking.
  - 🔴 **Occupied (Busy):** Displays vehicle registration number and entry timestamp.
  - ⚪ **Unavailable (Offline):** Marked with specific maintenance reason (sensor fault, cleaning, construction, etc.).

### 2. Role-Based Access Control (RBAC)
- 👑 **Admin:** Complete access to dashboard, slot availability controls, user accounts management, role changes, account deletion with confirmation, security audit logs, and analytics.
- 👷 **Staff:** Operational duties including vehicle entry registration, exit checkout, and marking bays offline/online for maintenance with reason notes.
- 🚗 **Regular User / Parker:** Public self-registration (strictly locked to `user` role on server), view available bays, self-register vehicle arrival and departure, and access private parking history.

### 3. Vehicle Entry & Exit Operations
- **Atomic Transactions:** Powered by SQLite in WAL mode (`BEGIN IMMEDIATE`) to prevent concurrent race conditions.
- **Double Booking Prevention:** Prevents two active vehicles from booking the same slot simultaneously.
- **Duplicate Plate Check:** Prevents a vehicle that is already actively parked from creating duplicate sessions.
- **Automated Duration Calculation:** Automatically tracks elapsed parking time in hours and minutes upon checkout.

### 4. Security & Audit Trail
- **Password Protection:** PBKDF2 with SHA-256 password hashing.
- **Input Validation:** Enforces minimum 8-character password policy with letter and number requirements.
- **Audit Logs:** Immutable security records for login successes/failures, user registrations, role modifications, and deletions. Features date filtering (Today, Last 7 Days, Last 30 Days, Custom) and administrative purge confirmation.
- **Admin Notifications:** In-app badge alerts for new user account signups and critical events.

### 5. Mobile-First & PWA Support
- **Mobile Bottom Navigation:** Quick 1-thumb navigation between Home, Slots, Park, History, and Admin.
- **PWA Ready:** Includes `manifest.json`, service worker (`sw.js`), and high-resolution icons. Can be installed directly to Android or iOS home screens like a native mobile app.

---

## 🚀 24/7 Cloud Deployment (No Laptop Required)

To keep this website running **permanently 24/7 without needing your laptop turned on or open**, deploy it for free using either **Render** or **Vercel**:

### Option A: Deploy to Render.com (Recommended for Free 24/7 Hosting)

Render offers free hosting that builds directly from this GitHub repository and keeps your app online 24/7.

1. Create a free account at [render.com](https://render.com).
2. Click **New +** > **Web Service**.
3. Connect your GitHub account and select your repository: `Kosto17/parking-management-system`.
4. Render will automatically detect the included `render.yaml` and `Procfile`.
   - **Name:** `parking-management-system`
   - **Runtime:** `Python 3`
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `gunicorn app:app`
5. Click **Create Web Service**.
6. Within 1-2 minutes, Render will provide a permanent public HTTPS URL (e.g., `https://parking-management-system.onrender.com`) that runs in the cloud 24/7!

---

### Option B: Deploy to Vercel (Instant Serverless)

This repository includes `vercel.json` and `api/index.py` configured for instant Vercel deployment:

1. Create a free account at [vercel.com](https://vercel.com).
2. Click **Add New...** > **Project**.
3. Import `Kosto17/parking-management-system`.
4. Click **Deploy**.
5. Your app will be live at `https://parking-management-system.vercel.app` immediately.

---

## 💻 Running Locally

If you wish to run the application locally on your computer:

```bash
# 1. Clone the repository
git clone https://github.com/Kosto17/parking-management-system.git
cd parking-management-system

# 2. Install dependencies
pip install -r requirements.txt

# 3. Run the application
python app.py
```

The application will start at `http://127.0.0.1:5000`.

---

## 🔑 Pre-Configured Test Accounts

The database initializes with 3 default accounts for testing all user roles:

| Role | Username | Default Password | Access Level |
| :--- | :--- | :--- | :--- |
| **Admin** | `admin` | `Admin@12345` | Complete system access & user management |
| **Staff** | `staff` | `Staff@12345` | Vehicle entry/exit & bay maintenance |
| **Parker** | `john_doe` | `User@12345` | Slot selection, vehicle booking & history |

> **Security Tip:** After your first login as admin, change the default password via the **Users** tab or password reset screen.

---

## 📁 Repository Structure

```text
parking-management-system/
├── app.py                  # Main Flask application and REST routes
├── auth.py                 # Authentication decorators, RBAC, password security
├── database.py             # SQLite schema, transaction helpers & 50 slot seeder
├── test_system.py          # Automated verification test suite (6/6 tests passing)
├── generate_icons.py       # PWA icon generation script
├── Procfile                # Gunicorn production entrypoint
├── render.yaml             # Render.com automated deployment configuration
├── vercel.json             # Vercel serverless configuration
├── requirements.txt        # Python package dependencies
├── api/
│   └── index.py            # Serverless deployment bridge
├── static/
│   ├── manifest.json       # PWA Web App Manifest
│   ├── sw.js               # Service Worker for offline shell & caching
│   ├── css/custom.css      # Mobile-first custom styles & slot animations
│   ├── js/app.js           # Client modal controls, slot click handlers & PWA prompt
│   └── icons/              # App icons (192x192 & 512x512)
├── templates/
│   ├── base.html           # Layout shell with mobile bottom nav & desktop topbar
│   ├── dashboard.html      # Real-time metrics & 50-slot visual grid
│   ├── slots.html          # Interactive slot management & zone filtering
│   ├── park.html           # Vehicle arrival & bay assignment form
│   ├── history.html        # Searchable parking session records & print view
│   ├── users.html          # Admin user management & RBAC controls
│   ├── audit_logs.html     # Security audit trail with date filters
│   ├── notifications.html  # System notifications & new registration alerts
│   ├── analytics.html      # Parking utilization & vehicle breakdown reports
│   ├── login.html          # Mobile sign-in with 1-tap demo credentials
│   ├── register.html       # Public user registration form
│   ├── forgot_password.html# Self-service password reset
│   └── setup_admin.html    # Initial administrator setup wizard
└── screenshots/            # Project showcase screenshots
```

---

## 🧪 Testing & Verification

A comprehensive automated test suite is included in `test_system.py`:

```bash
python test_system.py
```

Test coverage includes:
- ✅ Automatic creation and verification of exactly 50 slots (`Slot-01` to `Slot-50`).
- ✅ Public self-registration strictly assigning `user` role (privilege escalation prevention).
- ✅ Vehicle entry, occupancy state transitions, and checkout duration tracking.
- ✅ Prevention of duplicate active parking sessions for the same vehicle plate.
- ✅ Prevention of double-booking occupied slots.
- ✅ Slot maintenance reason tracking and status restoration.
- ✅ Strict Role-Based Access Control (RBAC) protecting administrative endpoints.

---

## 📄 License
This project is licensed under the MIT License.
