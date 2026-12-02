# LAN Academy Attendance System

**Created by Toqeer Ahmed**

A Flask and XAMPP MySQL/MariaDB attendance portal designed to run on one academy computer and be used from phones and computers on the same local network. Flask is used instead of FastAPI because its integrated sessions, Jinja templates, CSRF support, ORM, and migrations keep this server-rendered LAN application straightforward to operate offline.

## Features

- Admin, teacher, student, and permission-scoped staff accounts.
- Every signed-in role can change its own password from the **Change password** link; regular changes require the current password, while first-login/reset changes require a new password.
- Teacher-assigned classes, enrollments, timed six-digit attendance codes, live polling, late status, and absent marking when sessions close or expire.
- Attendance reports with date/class/student filters, CSV/PDF exports, attendance overrides with reasons, and audit history.
- XAMPP database backup download and restore, password reset and account activation controls.
- CSRF-protected forms, hashed passwords, forced password changes for seeded accounts, rate-limited invalid attendance-code attempts, and role/permission checks.
- Responsive interface assets are stored locally under `app/static/`; the app makes no runtime CDN requests.

## Requirements

- Python 3.11 or newer.
- XAMPP with its MySQL/MariaDB service running on the server computer.
- Windows computer that can remain on and connected to the academy LAN.
- Devices must be on the same LAN; internet access is not needed after setup.

## Simple daily start (after setup)

Use these steps after the app has already been installed and its database initialized:

1. Open **XAMPP Control Panel** and make sure **MySQL** is running.
2. Open the project folder in File Explorer.
3. Click the folder address bar, type `powershell`, and press **Enter**.
4. In the PowerShell window, paste these commands:

   ```powershell
   $env:PORT = "8081"
   $env:SECRET_KEY = "paste-the-same-secret-key-you-saved-during-setup"
   .\.venv\Scripts\python.exe .\run.py
   ```

   Keep the same secret key each time you start the app. If you did not save one during setup, remove the `SECRET_KEY` line; the app will still start, but signing in again may be needed after a restart.
5. Leave the PowerShell window open while people use the attendance system. On this computer, open `http://localhost:8081`. On phones or other computers, use the **LAN address** printed in the PowerShell window.

Port **8081** is used when XAMPP Apache is running on port 8080. If you stopped Apache, change the first command to `$env:PORT = "8080"` and use port 8080 in the browser address.

## Prepare the XAMPP database

1. Install and start XAMPP. In the XAMPP Control Panel, start **MySQL** (Apache is optional and only needed for phpMyAdmin).
2. Open `http://localhost/phpmyadmin` or connect to XAMPP MySQL and create the application database:

```sql
CREATE DATABASE academy_attendance
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;
```

By default, the app connects to `127.0.0.1:3306` as `root` with an empty password, a common local XAMPP configuration. For a password-protected MySQL account, set the connection URL in the same Command Prompt window before initializing the database:

```bat
set "DATABASE_URL=mysql+pymysql://root:YOUR_PASSWORD@127.0.0.1:3306/academy_attendance?charset=utf8mb4"
```

URL-encode special characters in the password. Prefer a restricted MySQL user instead of root for a long-running server.

## Install using Windows Command Prompt

Open **Command Prompt** (`cmd.exe`), then run these commands from the project directory:

```bat
cd /d "D:\academy-attendance-system"
py -3.11 -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## Initialize and seed the database

With XAMPP MySQL running and `academy_attendance` already created, initialize Flask-Migrate once and apply the initial schema:

```bat
flask --app run db init
flask --app run db migrate -m "Initial schema"
flask --app run db upgrade
python seed.py
```

`seed.py` creates any missing tables and sample records. For future schema changes, use `flask --app run db migrate -m "Describe change"` followed by `flask --app run db upgrade`. Do not run `db init` a second time if the `migrations` folder already exists.

## Secret key and start

Set a private, persistent secret key for session signing, then start the server. Keep the key private and do not commit it:

```bat
for /f "delims=" %i in ('python -c "import secrets; print(secrets.token_hex(32))"') do set "SECRET_KEY=%i"
python run.py
```

Keep this Command Prompt window open while the server is running. On later starts, open Command Prompt, go to the project folder, activate the environment, set the same persistent secret key, and run `python run.py`:

```bat
cd /d "D:\academy-attendance-system"
call .venv\Scripts\activate.bat
set "SECRET_KEY=your-saved-secret-key"
python run.py
```

The startup message prints both the local URL and the server's LAN URL on port **8080**. Give users the LAN URL, for example `http://192.168.1.10:8080`. Keep the server process running while the portal is in use. The default development server is intended for a trusted private LAN, not direct exposure to the public internet. To use another port, set `PORT` before startup.

### If port 8080 is already in use by XAMPP Apache

The Flask app and Apache cannot listen on the same port at the same time. To keep the attendance app on port 8080, open **XAMPP Control Panel** and click **Stop** next to **Apache**. Leave **MySQL** running, then start the app with `python run.py`. Apache is only needed for phpMyAdmin; create the database before stopping Apache if you use phpMyAdmin through XAMPP.

If Apache must remain running, keep it on 8080 and run Flask on another free port, for example 8081. In PowerShell, from the project folder with the virtual environment activated:

```powershell
$env:PORT = "8081"
python run.py
```

In Command Prompt, use:

```bat
set "PORT=8081"
python run.py
```

In that case, allow the chosen port through Windows Firewall and share the matching LAN URL, such as `http://192.168.1.10:8081`.

To customize code validity, lateness, or an optional IP subnet warning, set `ATTENDANCE_CODE_MINUTES`, `LATE_AFTER_MINUTES`, or `ACADEMY_LAN_SUBNET` with `set "NAME=value"` before startup (defaults are 10 minutes, 5 minutes, and no subnet check). Example: `set "ACADEMY_LAN_SUBNET=192.168.1.0/24"`.

## Find the server's LAN IP

`python run.py` prints the preferred LAN IP at startup. Alternatively, on Windows use:

```bat
ipconfig
```

Find the active Wi-Fi/Ethernet adapter and use its **IPv4 Address** (usually a private address starting with `192.168.`, `10.`, or `172.16`–`172.31`). Open `http://<that-address>:8080` from another device on the same network.

## Windows Firewall

Allow inbound TCP port 8080 on private networks. Open Command Prompt as Administrator and run:

```bat
netsh advfirewall firewall add rule name="Academy Attendance Flask" dir=in action=allow protocol=TCP localport=8080 profile=private
```

Avoid enabling this rule for public networks. Remove it when no longer needed:

```bat
netsh advfirewall firewall delete rule name="Academy Attendance Flask"
```

## First login and sample accounts

The seed creates these accounts; each is forced to choose a new password on first login:

| Role | Username | Initial password |
|---|---|---|
| Admin | `admin` | `ChangeMe123!` |
| Teacher | `teacher` | `Teacher12345!` |
| Student | `student` | `Student12345!` |
| Staff | `staff` | `Staff12345!` |

Change the initial admin password immediately. For a different initial admin password, set `ADMIN_PASSWORD` and optionally `ADMIN_USERNAME` before running `seed.py`. Temporary passwords for accounts created by an admin must contain at least 10 characters.

## Student and teacher sign-up

From the sign-in page, students and teachers can create their own accounts. Students provide their academy roll number and can sign in immediately; an administrator still needs to enroll them in classes. Teacher accounts remain inactive until an administrator activates them from **Teachers** in the admin area. After activation, an administrator must assign their classes before they can start attendance sessions.

## Admin workflow

Create classes, subjects, and batches; create student and teacher accounts; then create enrollments linking each student to a class and subject. Assign classes to teachers with comma-separated class IDs in the teacher form. A staff account receives no access until an administrator grants its permissions. Teachers can only start sessions for their assigned classes and subjects with enrollments.

## Backup

An administrator can use **Download database backup** in the sidebar. The app downloads a logical backup of all database tables; the **Restore database backup** page validates a prior backup and replaces the current data after explicit confirmation. Store backups somewhere safe and private. Also maintain normal XAMPP/MySQL backups as part of the server's backup routine.

## Tests

```bat
python -m pytest
```

The tests use isolated SQLite databases for speed and cover secure code shape, expiry, duplicate submissions, automatic absence marking, rate limiting, and permission enforcement.
