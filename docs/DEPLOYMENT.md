# Deployment & Installation Guide

RFP Response Assistant supports **seven real-world installation routes**, from a quick local demo to managed PaaS hosting, Coolify/Dokploy VPS stacks, split Vercel/Netlify frontends, Linux `systemd` VMs, and Kubernetes.

Every production route uses the **same security defaults**: `APP_ENV=production`, `AUTH_MODE=local|clerk|auth0|okta` (`disabled` is refused on startup), encrypted secrets at rest via a valid Fernet `ENCRYPTION_KEY`, `REQUIRE_APPROVAL_TO_EXPORT=1`, strict CSP (`script-src 'self'`), and **strictly read-only CRM lookup (`HTTP GET` only)**.

## Which route should we pick?

| Team / Setup | Recommended Route | Config File(s) | Effort |
| --- | --- | --- | --- |
| Local evaluation / pitch demo | Local script or 2-container Docker demo | `start.sh`, `docker-compose.yml` | 2 min |
| 10–100 person agency, zero DevOps | **Render**, **Railway**, or **Fly.io** (single container + volume) | `Dockerfile`, `render.yaml`, `railway.toml`, `fly.toml` | 5–10 min |
| Self-hosted agency VPS / Coolify / Dokploy / Portainer | Single-container Compose + Caddy auto-HTTPS | `docker-compose.prod.yml`, `deploy/Caddyfile.example` | 10 min |
| Edge-hosted frontend + API container | **Vercel** or **Netlify** + API container | `frontend/vercel.json`, `frontend/netlify.toml` | 15 min |
| Corporate Linux VM (no Docker) | `systemd` + Caddy/Nginx | `deploy/rfp-assistant.service`, `deploy/nginx-site.conf.example` | 15 min |
| Enterprise IT / EKS / GKE / AKS / k3s | Single-replica `StatefulSet` + PVC + Ingress | `deploy/k8s/deployment.yaml`, `deploy/k8s/secret.example.yaml` | 20 min |
| Future Supabase / Postgres migration | Postgres + `pgvector` schema blueprint | `deploy/supabase/schema.sql` | Port required |

> **Important architectural rule (SQLite WAL):** Do **not** run more than **one container/replica** against the same SQLite database file. For multi-agency SaaS, deploy one isolated container + persistent volume per agency.

---

## 1. Quick Single-Container Docker (VPS / Coolify / Dokploy / Portainer)

Unlike `docker-compose.yml` (two-service mock demo), the root `Dockerfile` builds the React SPA and serves both `/api/*` and the UI from **one non-root container** on port `8080`, storing DB, uploads, logs, and optional ChromaDB under `/data`.

```bash
python3 scripts/setup-env.py                 # generates .env (mode 0600) + Fernet ENCRYPTION_KEY
python3 scripts/preflight.py --docker --env-file .env # validates config without printing secrets
docker compose -f docker-compose.prod.yml up -d --build
```

Put `deploy/Caddyfile.example` (auto-HTTPS) or `deploy/nginx-site.conf.example` in front. Both configure `25 MB` upload limits (the app enforces the same limit itself, and `64 KB` for anyone not signed in) and `300s` proxy timeouts for slow LLM calls.

For Coolify / Dokploy / Portainer: point directly at the root `Dockerfile`, attach a persistent volume to `/data`, and paste the values from `.env.example`.

---

## 2. Managed PaaS One-Click (Render, Railway, Fly.io)

### Render
Commit or connect the repo using [`render.yaml`](../render.yaml):
- Attaches a 10 GB persistent disk at `/data` and checks `/api/health`.
- Generate and set `ENCRYPTION_KEY` in the Render Dashboard (`sync: false`):
  ```bash
  python3 -c "import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
  ```
- Render generates `BOOTSTRAP_TOKEN` for you; copy it from the Dashboard to create the first administrator.
- Optional LLM keys and read-only CRM tokens can be entered in the Render Dashboard or inside **Settings** (encrypted once `ENCRYPTION_KEY` is set).

### Fly.io
```bash
fly launch --no-deploy --copy-config
fly volumes create rfp_data --size 5 --region lhr
fly secrets set ENCRYPTION_KEY="$(python3 -c 'import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"
fly secrets set BOOTSTRAP_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
fly deploy
```
[`fly.toml`](../fly.toml) keeps `min_machines_running = 1` and `auto_stop_machines = "off"` so the SQLite volume stays attached cleanly.

### Railway
Connect the repo (uses [`railway.toml`](../railway.toml) and root `Dockerfile`), attach a persistent **Volume** mounted at `/data`, set `APP_ENV=production`, `SERVE_FRONTEND=1`, `DATA_DIR=/data`, `AUTH_MODE=local`, `TRUST_PROXY=1`, `CLIENT_IP_HEADER=X-Real-IP`, `COOKIE_SECURE=true`, `ENCRYPTION_KEY`, and `BOOTSTRAP_TOKEN`. Keep replicas at `1`.

### Heroku / Dokku / Buildpack hosts
[`Procfile`](../Procfile) starts Uvicorn binding `0.0.0.0:$PORT` with `APP_ENV=production`, so it refuses to start until you set `AUTH_MODE` (use `local`, `clerk`, `auth0` or `okta`). Also set `BOOTSTRAP_TOKEN`, `ENCRYPTION_KEY` and `TRUST_PROXY=1`, and attach persistent storage (or mount `/data`) before running in production.

---

## 3. Split Frontend (Vercel or Netlify) + API Container

The static Vite frontend runs cleanly on Vercel (`frontend/vercel.json`) or Netlify (`frontend/netlify.toml`). The Python FastAPI backend still needs a persistent container host (Fly.io, Railway, Render, VPS).

- **Recommended (first-party cookies):** Configure a `/api/*` reverse-proxy rewrite to your backend container so session cookies stay same-origin with `COOKIE_SAMESITE=lax`.
- **Direct cross-origin API:** Set `VITE_API_BASE_URL=https://api.your-agency.com/api` on Vercel/Netlify, and set on the backend:
  - `CORS_ORIGINS=https://bids.your-agency.com`
  - `COOKIE_SECURE=true`
  - `COOKIE_SAMESITE=none`

Note: `frontend/index.html` loads `/theme-init.js` externally so strict `script-src 'self'` CSP headers work across Nginx, FastAPI, Vercel, and Netlify without `'unsafe-inline'`.

---

## 4. Bare-Metal / Linux VM (`systemd`, no Docker)

1. Build the frontend once: `npm --prefix frontend ci && npm --prefix frontend run build`
2. Set up Python venv: `python3 -m venv backend/.venv && backend/.venv/bin/pip install -r backend/requirements.txt`
3. Generate config into `/etc/rfp-assistant/rfp-assistant.env` with `python3 scripts/setup-env.py --output /etc/rfp-assistant/rfp-assistant.env --data-dir /var/lib/rfp-assistant`.
4. Verify with `backend/.venv/bin/python scripts/preflight.py --env-file /etc/rfp-assistant/rfp-assistant.env`.
5. Install and enable [`deploy/rfp-assistant.service`](../deploy/rfp-assistant.service), then terminate HTTPS with Caddy or Nginx.

---

## 5. Kubernetes (EKS / GKE / AKS / k3s)

```bash
kubectl create namespace rfp-assistant
cp deploy/k8s/secret.example.yaml deploy/k8s/secret.yaml   # edit locally, never commit
kubectl apply -n rfp-assistant -f deploy/k8s/secret.yaml
kubectl apply -n rfp-assistant -f deploy/k8s/deployment.yaml
```

Uses a single-replica `StatefulSet` with a `ReadWriteOnce` PVC mounted at `/data`, non-root `securityContext`, dropped capabilities, `25m` upload annotation, `300s` proxy timeout, and liveness/readiness probes against `/api/health`.

---

## 6. Supabase / Managed PostgreSQL (Honest Status)

Supabase provides Postgres, `pgvector`, Storage, and Auth — not a persistent Python FastAPI container host.

- The **current runtime uses SQLite (WAL)** and local disk uploads (`DATA_DIR`).
- [`deploy/supabase/schema.sql`](../deploy/supabase/schema.sql) provides a ready-to-adapt PostgreSQL + `pgvector` schema mirroring all 17 tables, constraints, indexes, and the append-only `audit_log` trigger for any team choosing to port `backend/app/database.py`, `vector_store.py`, and upload storage to Supabase.

---

## 7. First Login, Backups & Diagnostics

- **First admin account:** Open the deployed URL in `AUTH_MODE=local` and complete the bootstrap form, entering the `BOOTSTRAP_TOKEN` you set on the server. In production the form is refused until `BOOTSTRAP_TOKEN` is set, so a stranger who finds a fresh deployment first cannot claim it. The token is only used once; you can remove it after the first admin exists.
- **SSO instead:** use Clerk / Auth0 / Okta with matching `*_ISSUER` / `*_DOMAIN` and `*_AUDIENCE`. With Clerk, set `CLERK_ORG_ID` to your organisation: only its members can sign in, and Clerk's `org:admin` / `org:member` roles are ignored without it (users must have that organisation active in their session).
- **SSO roles:** each account needs a role of `admin`, `brand_lead`, `editor` or `viewer` in its token (`role`, `groups` or `https://rfp-assistant/role`). Accounts without one are refused, except members of `CLERK_ORG_ID`, who become viewers. People are recognised by their permanent ID with your provider, so changing their email address does not let them approve their own bid, and an address the provider says is unverified is shown as `(unverified)`. Viewers can read every bid (including its budget notes) and approve proposals, so set `SSO_DEFAULT_ROLE=viewer` only if that is fine for everyone your provider signs in.
- **Approvals:** nobody can approve a bid they created or edited, and an approval is refused if the bid changed after the reviewer opened it. If one person does everything, set `ALLOW_SELF_APPROVAL=1`.
- **Sign-in limits (`AUTH_MODE=local`):** eight wrong passwords for one email address from one connection block that connection for five minutes. Once an account has had ten from anywhere, each connection gets only two, so guessing slows down but its owner can still sign in from somewhere new. At sixty, only browsers that person has signed in from before (in the last 180 days) get in; those keep their own count, so nobody else can lock them out.
- **Password rules (`AUTH_MODE=local`):** new passwords need 8 or more characters. Common words, keyboard patterns and the person's own name or email address are refused, even with digits or symbols added.
- **Forgotten passwords (`AUTH_MODE=local`):** an administrator opens Settings → Security and creates a one-time link for that person. It lasts 24 hours and works even while sign-ins are blocked. Everyone can change their own password under Settings → Account. If no administrator can sign in, create a link on the server:
  ```bash
  docker compose -f docker-compose.prod.yml exec app python -m app.reset_password admin@yourcompany.com
  ```
- **Sample data:** a production install starts without sample prices and case studies. Load or remove them under Settings → Branding, or set `LOAD_SAMPLE_DATA=1` before the first start.
- **Sign-in limit behind a proxy:** 20 wrong passwords from one address block sign-ins from it for five minutes. If the app sees every visitor as the same address, one person can lock everyone out, so tell it where to find the real one:

  | In front of the app | Setting |
  | --- | --- |
  | Your own Caddy or Nginx, Heroku | `TRUST_PROXY=1` |
  | Fly.io (set in `fly.toml`) | `TRUST_PROXY=1`, `CLIENT_IP_HEADER=Fly-Client-IP` |
  | Railway | `TRUST_PROXY=1`, `CLIENT_IP_HEADER=X-Real-IP` |
  | Render (set in `render.yaml`) | `TRUST_PROXY=1`, `CLIENT_IP_HEADER=CF-Connecting-IP` |
  | Several proxies of your own | `TRUST_PROXY=1`, `TRUST_PROXY_HOPS=<how many>` |

  Only name a header your host always sets itself; otherwise visitors can send their own and avoid the limit. If you add another proxy in front of one of these hosts (Cloudflare, or a Vercel/Netlify rewrite), the host's header holds that proxy's address, so use the header that proxy sets instead, and block direct access to the host so nobody can go round it.
- **Preflight check:**
  ```bash
  python3 scripts/preflight.py --env-file .env            # app runs directly on this machine
  python3 scripts/preflight.py --docker --env-file .env   # app runs in Docker
  ```
- **Online WAL-safe backup (safe while the app is running).** Only the account that makes an archive can read it, because it holds every bid and the password hashes. Keep it that way when you copy archives elsewhere:
  ```bash
  python3 scripts/backup.py backup --out ./backups --data-dir /data
  python3 scripts/backup.py verify --archive ./backups/rfp-backup-YYYYMMDD-HHMMSS.tar.gz
  ```
- **Restore (stop the app first):**
  ```bash
  python3 scripts/backup.py restore --archive ./backups/rfp-backup-YYYYMMDD-HHMMSS.tar.gz --data-dir /data --force
  ```
- **Backup and restore with Docker Compose** (the data is on a Docker volume, so run the script inside the container):
  ```bash
  # Back up while the app is running, then copy the archives to ./backups on this machine
  docker compose -f docker-compose.prod.yml exec app python scripts/backup.py backup --out /data/backups
  docker compose -f docker-compose.prod.yml cp app:/data/backups/. ./backups

  # Restore: stop the app, restore the archive already on the volume, start again
  docker compose -f docker-compose.prod.yml stop app
  docker compose -f docker-compose.prod.yml run --rm --no-deps app python scripts/backup.py restore --archive /data/backups/rfp-backup-YYYYMMDD-HHMMSS.tar.gz --force
  docker compose -f docker-compose.prod.yml start app
  ```
- **CRM safety:** All CRM integrations (HubSpot, Salesforce, Pipedrive, Zoho CRM) are strictly **read-only (`HTTP GET`)**. Legacy write endpoints return `405 Method Not Allowed`. Supply read-only-scoped tokens only.
- **Key storage:** Back up `ENCRYPTION_KEY` separately from database backups — losing it makes encrypted API keys in SQLite unreadable.
