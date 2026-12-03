# Vercel and Cloudflare deployment guide

This guide covers the current Flask application, not a generic static website. Use a staging database and test accounts first. Do not copy real student, staff, or payment data into a new hosting account until backups, access controls, and persistent file storage have been verified.

## Important platform fit

- **Vercel can run Flask** as a Python WSGI function. This repository includes `index.py`, Vercel configuration, and a build step that publishes immutable CSS, JavaScript, and vendor assets.
- **This app is not yet ready for a complete production deployment on Vercel.** Academy logos, profile photos, and class learning resources are written to local folders. Vercel function files are not durable storage, and this app does not yet have an object-storage adapter. Before using Vercel with real users, migrate all three upload locations to private durable object storage (for example, an R2/S3-compatible bucket), update upload and download code to use that adapter, and test authorization and upload-size limits.
- **Cloudflare Workers are not a drop-in host for this Flask/SQLAlchemy WSGI app.** Use Cloudflare DNS and Tunnel to publish the existing Docker application running on a persistent Linux host. This keeps the app, MySQL, and upload volumes in the supported container setup.

## Before either deployment

1. Push the reviewed application code to a private GitHub repository or a branch you control. Never commit `.env`, database URLs, Cloudflare tunnel tokens, passwords, production backups, or real student data.
2. Select a production database. Use MySQL 8 or a tested MySQL-compatible managed service, enable TLS and automated encrypted backups, and restrict network access. The database must not be publicly open to all IP addresses.
3. Generate a unique `SECRET_KEY` and strong database/admin passwords. Keep these in the provider's secret manager.
4. Back up the current database and all three file locations: `app/static/uploads`, `instance/profile_uploads`, and `instance/learning_materials`.
5. Test schema changes and account migration on a staging database before production. Run schema upgrades once, before routing real traffic; do not run migrations independently in each serverless request.

## Deploying the Flask handler to Vercel

This deploys the Flask request handler, but it does not make the current local-disk upload implementation production-safe. Complete the persistent object-storage work above before enabling file uploads for real users.

### 1. Import the GitHub project

1. In Vercel, choose **Add New → Project** and import this repository.
2. Set the project root to the repository root. Let Vercel detect the Python/Flask project; the committed `index.py` exports the Flask app.
3. Keep the build command from `vercel.json` (`python build_vercel_assets.py`). It copies only immutable assets into Vercel's `public/static` directory; it deliberately excludes mutable uploads.
4. Select Python 3.12 in the project settings. It is supported by Vercel and falls within this project's supported Python range; verify the deployment build before promoting it.

### 2. Configure environment variables

In **Project → Settings → Environment Variables**, set values separately for Preview and Production:

| Variable | Value |
| --- | --- |
| `DATABASE_URL` | TLS-enabled MySQL connection URL using the `mysql+pymysql` driver |
| `SECRET_KEY` | Unique random secret; do not reuse the development value |
| `ACADEMY_NAME` | The academy's display name |
| `SESSION_COOKIE_SECURE` | `true` |
| `TRUST_PROXY` | Keep `false` unless the trusted proxy chain and forwarded headers have been verified for this deployment |

Use a staging database and separate secrets for Preview. Do not add passwords or tokens to `vercel.json`, source files, or GitHub Actions logs.

### 3. Prepare the database and first administrator

From a trusted workstation or a protected CI runner, set the production database URL in the process environment without saving it in the repository. Back up the database, then run:

```powershell
python upgrade_schema.py
```

For a new database, set `SEED_DEMO_DATA=false`, a private `ADMIN_PASSWORD`, and optionally `ADMIN_USERNAME` in the same protected environment, then run the seed script once:

```powershell
python seed.py
```

Do not use the demo seed accounts on a public site. The seed script is idempotent; it does not reset an existing administrator's password. The schema upgrade adds tables, permissions, and sequential receipt numbers. If an upgrade fails, stop and restore/repair the staging database before retrying against production.

### 4. Deploy and verify

Install Node.js, then use the Vercel CLI from the repository root:

```powershell
npx vercel@latest login
npx vercel@latest link
npx vercel@latest dev
npx vercel@latest deploy
```

The last command creates a Preview deployment. Test the preview with synthetic data:

- `/health` reports `{"status":"ok"}`.
- Admin, teacher, staff, student, and parent permissions are correct.
- Teacher check-in/out, staff-authorized teacher attendance, payment review, receipt editing/voiding, and sequential receipt printing work.
- CSS and JavaScript load from `/static/`.
- Upload and private-download paths work through the completed durable-storage adapter. **Do not treat this check as passed while uploads still point to local folders.**

Only after these checks and the storage migration, promote through the Vercel dashboard or deploy the intended production branch. Add the custom domain in **Project → Settings → Domains**, follow the DNS instructions, and confirm HTTPS and secure cookies. Keep Preview isolated from Production.

### 5. Vercel operations and rollback

- Enable deployment notifications and review build/function logs after each release.
- Keep database migrations backward-compatible with the previous deployment; take a backup before each schema change.
- Roll back the Vercel deployment and the database separately when needed. Never assume a code rollback also reverses a database migration.
- Review current Vercel function, request-size, duration, and database connection limits before enabling larger uploads or higher traffic.

## Publish the app through Cloudflare Tunnel

This approach runs the included Docker app on a persistent Linux server and uses Cloudflare Tunnel for public HTTPS ingress. Cloudflare Tunnel makes outbound connections from the host, so the app does not need a publicly routable origin IP or open inbound web port.

### 1. Prepare the domain and server

1. Add a domain you control to Cloudflare and complete the registrar nameserver change. Confirm the zone is **Active**.
2. Provision a maintained Linux VPS or a container host with Docker Engine and the Compose plugin. Keep SSH access restricted and apply operating-system security updates.
3. Choose either the repository's MySQL container with its persistent Docker volume or a managed MySQL service. For a managed service, set the app's `DATABASE_URL` to that service and remove the unused local DB service only after checking your Compose configuration.
4. On the host, clone the intended GitHub branch. Copy `.env.example` to `.env`, replace every placeholder, set `SEED_DEMO_DATA=false`, and use private production credentials. Restrict `.env` permissions and do not commit it.
5. Set the following in `.env` so the app port is reachable only from the host running `cloudflared`:

   ```dotenv
   HOST_BIND_ADDRESS=127.0.0.1
   HOST_PORT=8080
   SESSION_COOKIE_SECURE=true
   ```

   Keep the database port unpublished. If `cloudflared` runs on a different host, use a private network and firewall rule rather than exposing the app publicly.

### 2. Start the application

From the project directory on the Linux host:

```sh
docker compose up --build -d
docker compose exec app python seed.py
```

The container startup runs `upgrade_schema.py` before Gunicorn starts. The one-time seed command creates the initial administrator without demo accounts when `SEED_DEMO_DATA=false`. Change the initial password after the first sign-in and remove `ADMIN_PASSWORD` from the runtime environment once it is no longer needed.

Check the app locally on the host before connecting the tunnel:

```sh
curl --fail http://127.0.0.1:8080/health
```

Confirm that the host firewall and Docker port binding do not expose port `8080` to the public internet.

### 3. Create and route a Cloudflare Tunnel

1. In the Cloudflare dashboard, open **Networks → Tunnels** and create a remotely managed Cloudflare Tunnel.
2. Install the `cloudflared` connector on the same host as the app, following the dashboard's current Linux instructions. Keep the tunnel token private and restrict access to its service configuration.
3. In the tunnel's **Public Hostnames** configuration, add a hostname such as `academy.example.com` and set the service to `http://127.0.0.1:8080`.
4. Save the route and wait for the connector to show **Healthy**. Cloudflare creates/routes the DNS record for the tunnel.
5. Do not add a second public DNS record pointing directly at the VPS. Do not expose port `8080` or the database port through the provider firewall.

Cloudflare terminates public HTTPS at its edge and carries origin traffic through the authenticated tunnel. If you configure a different proxy chain, review the app's `TRUST_PROXY`/`ProxyFix` settings and verify client IP and HTTPS headers rather than trusting arbitrary forwarded headers.

### 4. Production checks

Open `https://academy.example.com/health`, then test sign-in and each role using non-production accounts. Verify attendance entries, finance permissions, receipt sequence/void behavior, static assets, private uploads, and authorized downloads. Test from a network outside the server's LAN and confirm the origin's port is still unreachable directly.

In Cloudflare, leave dynamic application paths uncached. Do not cache authenticated HTML, login responses, payment pages, or private documents. Add security/rate-limit rules that do not block legitimate school users, and monitor tunnel health and application logs.

### 5. Backups and updates

- Back up MySQL and all Docker upload volumes independently, encrypted and off-host. Test restoring both database and files.
- For an update, back up first, deploy the reviewed Git revision, let the container run the additive schema upgrade, check `/health`, and smoke-test the critical workflows.
- Keep a previous image/revision available. Roll back the app and database deliberately; never restore a database backup over newer production data without an approved recovery plan.

## Official provider references

- [Vercel: Deploy a Flask app](https://vercel.com/docs/frameworks/backend/flask)
- [Vercel: Python runtime and entrypoints](https://vercel.com/docs/functions/runtimes/python)
- [Cloudflare: Cloudflare Tunnel](https://developers.cloudflare.com/tunnel/)
- [Cloudflare: Python Workers](https://developers.cloudflare.com/workers/languages/python/) — a separate runtime, not this Flask WSGI app
