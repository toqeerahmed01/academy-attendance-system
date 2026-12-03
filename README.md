# School Management System
![CI Tests](https://github.com) ![Python 3.11+](https://shields.io) ![Flask](https://shields.io) ![License: MIT](https://shields.io)

**Created by Toqeer Ahmed**

A complete school management system built with Flask and MySQL/MariaDB. It includes student and staff attendance, fee and payment tracking, examinations, timetables, parent access, assignments, announcements, and reporting. It can run on a local school network or be deployed to a container-capable hosting provider.

## Screenshots

| Public academy home | Admin dashboard |
| --- | --- |
| ![Public academy home and portal access options](docs/screenshots/01-landing-login.png) | ![Administrator dashboard with school overview](docs/screenshots/02-admin-dashboard.png) |

| Fees and payments | Teacher dashboard |
| --- | --- |
| ![Administrator fees and payments management](docs/screenshots/03-attendance-fees.png) | ![Teacher dashboard with classes and attendance tools](docs/screenshots/04-teacher-dashboard.png) |

| Student portal |
| --- |
| ![Student portal with attendance and academic information](docs/screenshots/05-student-portal.png) |

**Keywords:** school management system, school ERP, student attendance system, teacher attendance, fee management system, school fee tracking, exam results, parent portal, timetable management, Flask school software

## Features

- Academy-branded public home and shared sign-in for admins, teachers, students, parents, and staff; student, teacher, and staff sign-ups require unique email addresses.
- Academy name, logo, and portal colors configurable by an administrator, with academy branding across the public home page, sign-in, navigation, browser tab/favicon, and printable payment receipts.
- Every signed-in role can manage its own name, email, supported phone field, and profile photo from **My profile**, and change its password; regular password changes require the current password, while first-login/reset changes require a new password.
- Teacher-assigned classes, enrollments, timed six-digit attendance codes, live polling, direct teacher roll calls without student codes, teacher self check-in/check-out, staff-authorized teacher attendance entry, late status, and absent marking when sessions close or expire.
- Attendance reports with date/class/student filters, CSV/PDF exports, attendance overrides with reasons, and audit history.
- Manual and recurring fee invoices, class-based monthly tuition (default due day 1), one-time exam fees, partial cash receipts, payment-reference submissions, staff verification, and printable payment receipts.
- Exam scheduling, teacher-entered results, class timetables with conflict checks, parent accounts linked to selected students, administrator-controlled parent access removal that anonymizes accounts while retaining payment/audit history, and audience-targeted announcements.
- Separate live-data dashboards for administrators, teachers, students, parents, and staff, with class/child-scoped views, upcoming schedules, academic progress, notifications, and role-aware shortcuts.
- Academic-year date filters for administrator dashboard reports, staff self-service check-in/check-out and assigned tasks, editable teacher designations and administrator-controlled account roles, expense tracking with audit-preserving voids, and private class-scoped homework and learning-material uploads.
- Finance staff can edit confirmed payment details, void receipts without deleting their audit history, and print permanent sequential receipt numbers.
- Persistent in-app notices for new assignments, exams, fee invoices/payment reviews, announcements, and staff tasks; global search returns only records visible to the signed-in role, with optional persistent dark mode.
- XAMPP database backup download and restore, password reset and account activation controls.
- CSRF-protected forms, hashed passwords, forced password changes for seeded accounts, rate-limited invalid attendance-code attempts, and role/permission checks.
- Responsive, mobile-collapsible navigation, dashboard cards, fee forms, and payment tables use assets stored locally under `app/static/`; the app makes no runtime CDN requests.
- Docker deployment files and a database health endpoint for providers that support containers.

## Requirements

- Python 3.11 or newer.
- For a local Windows installation: XAMPP with MySQL/MariaDB and a computer connected to the academy LAN.
- For online deployment: Docker on a host that supports containers, a MySQL-compatible database, a domain name, and HTTPS.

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

## Initialize or update the database

With the database running and `DATABASE_URL` configured, create any missing tables and permission records:

```bat
python upgrade_schema.py
```

This update is additive: it creates missing tables and does not delete existing records. Run it after pulling a version that adds tables, then restart the app. It does not alter existing columns.

The dashboard upgrade adds new tables for academic years, learning content, staff attendance/tasks, expenses, and notifications. Set an academic year under **Admin dashboard → Academic years** to filter dashboard date-based reports; this only filters reporting and does not rewrite, migrate, or associate existing records.

The admissions permission is added by the same upgrade command. It does not require a new table or change existing student records.

For a local demo installation, create the sample accounts and records:

```bat
python seed.py
```

For online hosting, use `SEED_DEMO_DATA=false` and set a private `ADMIN_PASSWORD` before running `seed.py`; this creates only the first administrator and permissions, not public demo accounts.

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

## Local demo accounts

The default local demo seed creates these accounts; each must choose a new password on first login:

| Role | Username | Initial password |
|---|---|---|
| Admin | `admin` | `ChangeMe123!` |
| Teacher | `teacher` | `Teacher12345!` |
| Student | `student` | `Student12345!` |
| Staff | `staff` | `Staff12345!` |

Do not use these demo accounts on a public deployment. Set `SEED_DEMO_DATA=false`, `ADMIN_PASSWORD`, and optionally `ADMIN_USERNAME` before running `seed.py` online. Temporary passwords for accounts created by an administrator must contain at least 10 characters.

## Student, teacher, and staff sign-up

From the academy home or sign-in page, students, teachers, and staff can create accounts with an email address. New accounts can sign in with either their email or username; the app does not currently send email verification messages. Students who self-register can sign in immediately, but an administrator still needs to enroll them in classes. Administrators can also admit students directly from **Admissions**, creating the portal account and initial class/subject enrollments together. Teacher and staff accounts remain inactive until an administrator activates them. A staff account receives no module permissions until an administrator grants them under **Staff → Permissions**.

The public academy home and sign-in use the academy's configured name, logo, and theme colors. Students, teachers, and staff can request accounts from the public page; teacher and staff accounts require administrator activation. Parents sign in through the same login form with academy-issued credentials; administrators create parent accounts and link children, and parent self-registration is not enabled. The family portal includes a direct **View and pay fees** link, and due recurring invoices are generated for linked students when parents open their portal. Students can view only their own profile, classes, attendance, fees and payment status, exam results, timetable, and announcements. Their dashboard includes upcoming exams, a weekly timetable preview, and outstanding-fee reminders; recurring invoices appear in the portal on their monthly due date. Families can submit configured transfer or wallet references, while in-person cash is recorded by academy finance staff. Students, teachers, and staff may optionally upload a profile photo during sign-up; administrators can add, replace, or remove photos from account management. Photos are stored outside the public static directory and served only to the account owner, that student's linked parent, administrators, and staff whose permissions cover the account. The same student photo appears on payment receipts. Official records such as roll number and enrollments are managed by the academy.

## Teacher manual roll call

Teachers can either start a timed code session or use **Manual roll call** on their dashboard to record attendance for an enrolled class and date. Manual roll calls save a closed attendance session directly, so students do not need to enter a code. During any session, the teacher can also mark or correct individual students from the **Direct roll call** roster; these records appear in the existing attendance history and reports.

## Admin workflow

Create classes, subjects, and batches, then use **Admissions** to create student accounts and enroll them in one or more class/subject pairs. An admission account is active immediately and requires a password change at first sign-in. Existing student accounts can still be managed under **Students** and enrolled separately under **Enrollments**. An administrator can grant the separate **Admit students and assign their initial class enrollments** permission to selected staff, including an accountant, from **Staff → Permissions**; this does not grant broader student-account management. In **Teachers**, select one or more classes from the **Assigned classes** multi-select. Teachers can open exams for their assigned classes and upload or update enrolled students' marks and remarks. Use **Fee plans** to set recurring class tuition (due day 1 by default) or a one-time fee linked to an upcoming exam. Plans invoice currently enrolled students when the due day arrives; opening **Fees and payments** or a student's portal generates each invoice only once. Use **Fees and payments** for custom invoices, correcting descriptions before payment, recording cash received in person, and reviewing submitted transfer or wallet references. Cash receipts are immediately marked paid and printable; partial cash payments are supported. Payment records preserve their audit history: an invoice with any payment history cannot be edited or deleted, and deleting a plan does not delete invoices already issued. This release records and verifies payments manually; it does not charge cards or connect to a payment provider automatically.

Schedule exams and enter marks for enrolled students under **Exams and results**. Add class periods under **Timetable**; overlapping periods for a class or teacher are rejected. Create parent accounts under **Parent accounts** and link only their children. Announcements can target all users or a selected role. A staff account receives no access to a module until an administrator grants its permission.

### Academy branding and accountant access

Sign in as an administrator and open **Academy branding** to set the academy name, upload a PNG, JPG, or WebP logo (up to 2 MB), and choose primary and accent colors for the portal. Use **Suggest colors from logo** to sample a palette from the academy logo, then adjust the color pickers and save. Theme colors update across the navigation, buttons, dashboard, and accessible text treatments. The name and logo appear on portal pages, the browser tab, and verified payment receipts. If no logo is configured, the portal uses its built-in academy mark. The app stores logos and profile photos locally; the included Docker Compose setup uses a persistent volume for uploads.

To give an accountant access, create a staff account with the job title **Accountant**, then open **Staff → Permissions** and grant **Manage fee plans, invoices, and payment channels; record cash, verify payments, and print receipts**. This finance permission allows the accountant to manage fee plans and invoices, record cash, review payments, edit confirmed payment details, void receipts while preserving their audit trail, and print sequentially numbered receipts. Administrators retain full access and can grant other module permissions to staff as needed.

Teachers can publish assignments and class-specific learning resources under **Assignments and materials**. Supported uploads are PDF, PNG/JPG/WebP, DOCX, PPTX, and XLSX, up to 20 MB. Files are stored outside the public static directory and download access is checked against the student's enrollment, parent's linked children, or teacher's assigned classes. Students and linked parents can view the due dates, instructions, and resources but cannot upload submissions.

Teachers can check themselves in and out from their dashboard. Administrators can grant **Record and correct teacher attendance** to staff who need to enter or correct teacher check-in/out times; those changes are audit logged. Staff accounts receive a private staff dashboard, can check themselves in and out, see their tasks and relevant announcements, and update assigned task status. An administrator or staff member with **Manage staff** can view team attendance and assign tasks. Staff and teacher designations can be edited in account management; only administrators can change a teacher account's access role. Expenses are finance-permission protected; voiding preserves the record and audit trail rather than deleting it. Notifications are stored per recipient and opened/read only by that account. The notification center is available from the top navigation; global search limits results to the current user's role and assigned classes/children. Dark/light mode preference is stored in the browser.

The portal adapts to phone screens: the academy landing page, collapsible navigation, dashboard cards, teacher assignment form, fee entry forms, and finance tables reflow for narrow displays. Students and staff can open the same local-network or hosted portal in a mobile browser; no separate mobile app is required.

## Public internet launch checklist

The local XAMPP setup and Flask development server are for a trusted private network only. Do not expose them directly to the internet. Before inviting families or staff to an online portal:

1. **Choose and secure a host.** Use a maintained container host or Linux VM, a supported MySQL-compatible managed database, and a domain you control. Keep the database on a private network; never publish its port.
2. **Configure DNS and HTTPS.** Point the domain to the host, terminate TLS with the hosting provider or a maintained reverse proxy, and redirect HTTP to HTTPS. Configure the host firewall to accept public web traffic only; do not expose the Flask/Gunicorn or database ports directly.
3. **Set private production configuration.** Store secrets in the provider's secret manager or a private environment file, not in Git or a Docker image. Set a unique random `SECRET_KEY`, strong separate database passwords, the production `DATABASE_URL`, the academy name, and `SESSION_COOKIE_SECURE=true`. Set `TRUST_PROXY=true` only if exactly one trusted reverse proxy is in front of the app, and prevent public access to the app port so clients cannot spoof forwarded headers.
4. **Persist and protect files.** Attach durable storage to `/app/app/static/uploads` for academy logos, `/app/instance/profile_uploads` for private profile photos, and `/app/instance/learning_materials` for private class resources. Restrict storage access and include all three locations in encrypted backups; profile photos and learning materials may contain private information.
5. **Create the initial administrator safely.** Set `SEED_DEMO_DATA=false`, a private `ADMIN_PASSWORD`, and optionally `ADMIN_USERNAME`. Run `python seed.py` once from the deployed app. Do not use demo credentials on the internet. Complete the admin's first-login password change, configure the academy name/logo, and review staff permissions.
6. **Verify before launch.** Check `/health`, sign in as the administrator, test student/staff sign-up and approval, confirm that each role sees only permitted records, verify receipt printing, and confirm HTTPS and secure cookies in a browser. Use a test account and test data before importing real student records.
7. **Operate the service.** Enable host and database security updates, monitor application/database health and error logs, set backup retention and alerting, and test a restore before relying on backups. Document who can access production and who responds to outages or suspected account exposure.

For ongoing releases, deploy a reviewed image from the intended Git revision, let the container startup apply additive schema updates, check application and database health, and keep a rollback path. Back up the database and upload volume before upgrades. Do not run `seed.py` again with demo seeding enabled on a live academy.

## Optional online hosting with Docker

The repository includes Docker files for container-capable hosts. No cloud account or resource is created automatically; the owner chooses and operates the hosting provider.

1. Install Docker Desktop (Windows) or Docker Engine (Linux) on the host.
2. In the project folder, copy `.env.example` to `.env` and open `.env` in a text editor.
3. Replace every `replace_...` value with private random values. Keep `MYSQL_PASSWORD` and the password inside `DATABASE_URL` identical. Keep `.env` private; it is excluded from Git.
4. For a local container test, leave `SESSION_COOKIE_SECURE=false` and `TRUST_PROXY=false`. For public HTTPS hosting, follow the launch checklist above, set `SESSION_COOKIE_SECURE=true`, and set `TRUST_PROXY=true` only when the host places exactly one trusted reverse proxy in front of this app. On other container providers, mount persistent storage at `/app/app/static/uploads` for logos and `/app/instance/profile_uploads` for private profile photos.
5. From PowerShell or a terminal in the project folder, start the services:

   ```sh
   docker compose up --build -d
   ```

6. Create the first administrator once:

   ```sh
   docker compose exec app python seed.py
   ```

   With `SEED_DEMO_DATA=false`, this creates no sample teacher/student accounts. The admin username and password come from the private `.env` values.
7. Check `http://localhost:8080/health` locally, or configure the hosting provider's HTTPS domain to forward to the container port. The database is on a private container network and is not published to the internet.

For a different provider, use its container deployment interface with the same Dockerfile and set `DATABASE_URL`, `SECRET_KEY`, `ACADEMY_NAME`, and the appropriate HTTPS/proxy settings. Use a managed MySQL database or another tested MySQL-compatible service, enable automated encrypted backups, and do not expose the database port publicly. The included Compose file is a self-managed example, not a substitute for provider-specific firewall, backup, TLS, and monitoring configuration.

### Vercel and Cloudflare

See the [Vercel and Cloudflare deployment guide](DEPLOYMENT_GUIDE.md) for provider-specific setup, platform limitations, database initialization, secrets, domains, and production checks. Vercel can run the Flask request handler, but this app's mutable uploads require durable object storage before Vercel is suitable for a complete production deployment. Cloudflare should be used as a secure proxy/tunnel in front of the included container on a persistent host; Cloudflare Workers are not a drop-in WSGI host for this Flask application.

### Payment processor note

Academy administrators can add country-specific payment channel names and instructions in the app without changing code; families submit a transaction reference and an administrator or accountant with finance permission verifies it. A printable receipt becomes available after approval. Automatic checkout/webhook integrations (for example, Stripe, PayPal, or a country-specific wallet) are not included yet. A provider must be selected and integrated before the app can automatically charge or verify online transactions.

## Backup

An administrator can use **Download database backup** in the sidebar. The app downloads a logical backup of all database tables; the **Restore database backup** page validates a prior backup and replaces the current data after explicit confirmation. Academy logos, profile photos, and learning materials are stored separately from the database, so include `app/static/uploads`, `instance/profile_uploads`, and `instance/learning_materials` (or the Docker `academy_uploads`, `academy_profiles`, and `academy_learning_materials` volumes) in the server's file-backup routine. Store database and upload backups encrypted, access-restricted, and separately from the production host; periodically test restoring both together. Also maintain normal XAMPP/MySQL backups for local installations.

## Tests

```bat
python -m pytest
```

The tests use isolated SQLite databases for speed and cover attendance, email login and staff approval, private uploads and access boundaries, role-specific dashboards and teacher-role administration, academic-year reporting, staff and teacher attendance, class-scoped learning materials and notifications, expenses, finance review, editable/voided sequential receipts, academy branding, parent data isolation, exams/results, timetable conflicts, announcements, and permission enforcement.
