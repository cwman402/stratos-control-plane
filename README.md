# Stratos — Infrastructure Control Plane

**One web interface for your Linux and Windows machines: run containers and processes, publish services across both systems, and create AWS-style sub-systems with quotas, API keys, secrets, health checks and scheduled backups.**

Stratos is a self-hosted DevOps control plane built for a Linux host plus a Windows host reachable through WSL interoperability. It is a single FastAPI process backed by SQLite, with a dependency-free web UI.

## Highlights

- **Mission control** — live CPU / memory / disk telemetry, process counts, service-fabric map, subsystem quota usage and audit feed for both nodes.
- **Subsystems** — isolated “accounts”, each with its own Docker bridge network, Windows workspace, hard quotas (vCPU, memory, instances, volumes), gateway routes and a hashed API key.
- **Blueprints & deployments** — one-click cross-OS stacks, custom JSON blueprints, “save subsystem as blueprint”, deployment history and rollback/redeploy.
- **Instances** — Docker containers on Linux and supervised PowerShell processes on Windows, with start / stop / restart, logs and health checks.
- **Cross-OS gateway** — every published instance gets a route at `/gw/<subsystem>/<service>/`, authenticated by session or subsystem API key, and is probed from both Linux and Windows.
- **Secrets vault** — write-only encrypted values injected into workloads as environment variables at launch.
- **Health checks, self-healing & alerts** — scheduled HTTP/TCP probes, incident timeline, automatic restarts, and notifications to webhooks, Slack, Discord, Telegram or ntfy.
- **Scheduler & backups** — cron-style jobs for volume and database backups, restores, restarts, Docker cleanup, history cleanup and commands on either host.
- **Deep Linux & Windows control** — services/systemd, processes, terminals, files, listening ports, firewalls, systemd timers/cron, Task Scheduler, Windows Event Viewer, startup items, package/hotfix inventory, users/SSH keys and disk usage.
- **Audit trail** — launches, actions, probes, root operations, file writes, secret rotations, deployments, job runs and alert deliveries are recorded.

## Architecture

```
 Browser
    │ HTTP + WebSocket (cookie session)
    ▼
 Stratos control plane (FastAPI + SQLite)
    ├── Docker CLI / psutil ──► Linux host
    │                            containers, networks, volumes, systemd, files,
    │                            bash PTY, privileged root helper (Docker + nsenter)
    └── powershell.exe (WSL interop) ──► Windows host
                                 supervised PowerShell processes, services, tasks,
                                 firewall, event log, files, processes
```

- **Backend**: Python 3.10+, FastAPI, uvicorn, SQLite (stdlib), httpx, psutil, cryptography.
- **Frontend**: vanilla JS SPA with bundled xterm.js, Inter and JetBrains Mono; no Node build step.
- **Grouping model**: a subsystem maps to a Docker network on Linux and a workspace folder on Windows; instances, volumes, services, secrets, health checks and deployments reference it.

## Requirements

- Linux host with **Docker** reachable by the user running Stratos (member of the `docker` group) — required for subsystems, containers, volumes, backups and the privileged root helper.
- Python 3.10+ and `pip`.
- **For the Windows node**: WSL2 with Windows interoperability enabled and a Windows account with Administrator rights. Without it the Windows node shows offline and Windows actions fail cleanly.
- `curl` on Linux for fast probes and health checks; PowerShell 5.1+ on Windows.

## Quick start

```bash
git clone https://github.com/cwman402/stratos-control-plane.git
cd stratos-control-plane

python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

./run.sh
```

Open **http://127.0.0.1:8080** (from Windows, `http://localhost:8080` normally works through WSL localhost forwarding).

- Username: `admin`
- Password: generated on first start and stored in `data/admin-password.txt` (mode `0600`). Change it from the avatar menu; the file is updated so you can always find the current password.
- Locked out? Reset from the shell without restarting:
  ```bash
  .venv/bin/python scripts/reset_password.py            # re-apply the password in data/admin-password.txt
  .venv/bin/python scripts/reset_password.py 'new-pass' # set a specific password (8+ characters recommended)
  ```

### Run in the background

```bash
nohup ./run.sh > data/server.log 2>&1 &
# run.sh writes its PID to data/server.pid and refuses to start a duplicate on the same port
kill "$(cat data/server.pid)"
```

An example systemd unit is in `scripts/stratos.service` (edit the user, path and Python path placeholders first).

### Configuration

| Variable | Default | Purpose |
|---|---|---|
| `STRATOS_HOST` | `127.0.0.1` | Bind address. Keep localhost unless you put Stratos behind TLS / a trusted network. |
| `STRATOS_PORT` | `8080` | Listen port |
| `STRATOS_ADMIN_USERNAME` | `admin` | Initial admin username |
| `STRATOS_ADMIN_PASSWORD` | generated | Initial password override (does not overwrite an existing user) |
| `STRATOS_DATA_DIR` | `./data` | SQLite DB, password file, vault key, logs, PID, backups |

## Feature guide

### Subsystems

Create as many isolated environments as you like from **Subsystems**. Each subsystem gets:

| Resource | Linux side | Windows side |
|---|---|---|
| Network / namespace | Docker bridge network `stratos-<id>` with its own CIDR (auto-picked or /16–/28) | workspace `C:\ProgramData\Stratos\subsystems\<id>` |
| Quotas | vCPU, memory, instances, volumes — enforced at launch | counted at launch |
| Identity | subsystem id + API key (`stk_…`, stored as SHA-256, shown once) | same key covers Windows routes |

Edit quotas (never below current usage), rotate API keys, or delete/force-teardown a subsystem and everything inside it.

### Blueprints & deployments

Built-in blueprints:

| Blueprint | What it creates |
|---|---|
| Cross-OS Starter | Nginx on Linux + HTTP echo API on Windows, shared volume, gateway routes, health checks |
| Nginx Site | Single health-monitored Nginx container with persistent web root |
| Linux API + Worker | Python HTTP API container + Alpine background worker + shared volume |
| Windows Automation Lab | Windows HTTP echo API + supervised PowerShell heartbeat worker |

- **Deploy stack** creates a new subsystem and applies the definition; the new subsystem API key is shown once when it completes.
- Failures roll back anything created during the attempt; failed deployments stay in history with the error.
- **Save subsystem as blueprint** exports volumes, instances, images/commands, env vars, gateway publishing and health settings (never secrets).
- **Import JSON** accepts a custom definition; it is validated before it enters the catalog.
- **Roll back / Redeploy** tears down the deployment's subsystem and recreates it from the stored definition. This is destructive: runtime data written since the deploy is lost and the gateway API key changes.

### Instances

**Linux containers** (Docker on the subsystem network, published ports bound to `127.0.0.1` on the Linux host):
- Templates: Nginx, Python HTTP server, Alpine worker, custom image + optional `sh -c` command.
- CPU/memory limits, environment variables, optional volume mount, optional gateway publishing.
- Start / stop / restart / delete and log viewer.

**Windows processes** (hidden PowerShell processes supervised by Stratos):
- Templates: HTTP echo API (built-in TCP listener returning JSON with host, instance, path and time) or custom PowerShell command.
- Launched detached via WMI by a bootstrap script; stdout/stderr redirected to log files; PID tracked in SQLite.
- Start / stop / restart / delete and log viewer. Windows processes are supervised processes, not VMs; CPU/memory count against quotas but are not OS-enforced limits.

### Services & cross-OS gateway

Routes live at:

```
http://127.0.0.1:8080/gw/<subsystem-id>/<service-slug>/
```

Authentication: a logged-in session or the subsystem API key.

```bash
curl -H "X-API-Key: $STRATOS_API_KEY" http://127.0.0.1:8080/gw/<subsystem-id>/<service>/
# or
curl -H "Authorization: Bearer $STRATOS_API_KEY" http://127.0.0.1:8080/gw/<subsystem-id>/<service>/
```

- All common HTTP methods are proxied; query strings and headers are forwarded; Stratos auth headers/cookies are stripped before reaching upstreams.
- **Reachability probes** test every service from both nodes: Linux targets via `127.0.0.1`, Windows targets via the WSL host address; Windows probes use `localhost`.
- **Register service** attaches a route to an exposed instance that does not yet have one.
- The gateway buffers responses (no streaming/WebSocket upgrade) and expects HTTP upstreams.

### Secrets

- Values are encrypted at rest with **Fernet (AES-128-CBC + HMAC)** using `data/secrets.key` (generated on first use, mode `0600`).
- The API and UI are write-only: plaintext values are never returned after saving.
- Select secrets in **Launch instance** to inject them as environment variables named after the secret. Explicit env vars with the same name override the secret.
- Rotating changes the value for future launches; running workloads keep the value they started with.
- Blueprints and exports never include secrets. Deleting a subsystem deletes its secrets.

> **Back up `data/secrets.key` with your database.** Without that key, stored secrets and alert-channel credentials cannot be decrypted.

### Health checks, self-healing & alerts

- Every service gets a health check automatically. Probes run from the Linux node on each check's interval (5–3600 s):
  - **HTTP**: GET path, expected status such as `2xx`, `200` or `2xx,3xx`.
  - **TCP**: attempt a connection to the published port.
- Configure timeout, failure threshold, restart cooldown and enabled state per check; **Run now** probes immediately.
- After the failure threshold, Stratos records a `service.down` incident, sends alerts and (if enabled) restarts the instance, bounded by the cooldown. Recovery records `service.recovered`.
- Crashed instances (`exited`, `failed`, `missing`) keep being probed so they can be healed. Intentionally stopped instances pause monitoring and reset when started.
- **Alert channels**: generic webhook (JSON), Slack incoming webhook, Discord webhook, Telegram bot, ntfy topic. Subscribe to all events or specific ones: service down/recovered, auto-restart, job failed/succeeded, deployment succeeded/failed/rollback, backup restored.
- Credentials are encrypted with the vault key and shown masked; the delivery log records every attempt and failure.

### Scheduler & backups

- 5-field cron expressions (`minute hour day month weekday`) in the server's local timezone, with presets and next-run preview. Runs at most once per minute; the same job never overlaps itself.
- Job types:
  - Back up one volume (Linux `.tar.gz` under `data/backups/`; Windows `.zip` under `C:\ProgramData\Stratos\backups`).
  - Back up all volumes.
  - Back up the SQLite database plus a copy of `secrets.key`.
  - Restart an instance.
  - Run a command: bash on Linux (optionally as root via the privileged helper) or PowerShell on Windows; 120 s timeout.
  - Clean up old events, job runs, incidents, alert deliveries and deployment rows.
  - Prune dangling Docker images.
- Manual **Run now**, per-run output viewer, enable/disable, and a backups list with download (Linux), restore (Linux and Windows) and delete.
- Restores overwrite the entire volume and are refused while a running instance is attached. Every restore records a backup note and raises an alert.
- Storage rows also offer **Back up now** for immediate snapshots.

### Linux node

Tabs: **Overview**, **Services**, **Network & firewall**, **Automation**, **Maintenance**.

- Telemetry, disks, IPs, top processes, kill process (root fallback via helper).
- Systemd unit control (start / stop / restart) as root through the helper.
- Listening TCP sockets with process/PID/exposure; UFW status/meta/rules (iptables fallback).
- Systemd timers and cron entries (`/etc/crontab`, `/etc/cron.d`, user crontabs).
- Upgradable apt packages (security flags, reboot-required badge), top-level disk usage analyzer, users/groups/SSH-key overview.
- **Terminal**: real PTY bash. Toggle **Root shell** (with confirmation) to run an unrestricted root bash on the host by entering PID 1's namespaces from a short-lived privileged Alpine container. Root mode resets when leaving the page.
- **Files**: browse/edit/upload/download/delete with optional root mode. Top-level system directories, the service user's home directory and the project folder are protected from one-click deletion.

### Windows node

Tabs: **Overview**, **Services**, **Network & firewall**, **Automation**, **Maintenance**.

- Telemetry via CIM/PowerShell, top processes, kill process (system-critical processes protected).
- Windows services: filter, start, stop, restart with confirmations.
- Listening TCP sockets with process names; firewall profiles and inbound rule search with enable/disable toggles.
- Scheduled Tasks: search, Run, Enable/Disable.
- Event Viewer: System or Application log, errors only or errors + warnings.
- Startup programs (`Win32_StartupCommand`) and installed hotfixes (`Get-HotFix`).
- **Terminal**: line-mode PowerShell executed on the Windows host (`cd`, `clear`, `exit`, Ctrl+C).
- **Files**: browse/edit/upload/download/delete across drives with Administrator rights. Drive roots, `C:\Windows`, `C:\Program Files*`, `C:\ProgramData\Stratos`, `C:\Users` and the current user's profile are protected from one-click deletion.

### Files & command bar

- Shared file UI with breadcrumbs, folder creation, multi-file upload (5 MB per file), download (6 MB cap), inline text editor (Ctrl/⌘+S to save) and recursive delete confirmation.
- `Ctrl+K` / `⌘K` opens the command bar: jump to any page, open a terminal/root shell, launch an instance, create a subsystem, register a service, change password or sign out.

## API overview

All `/api/*` routes except `/api/health` and `/api/auth/login` require the session cookie. `/gw/*` and the terminal WebSocket accept session auth; the gateway also accepts `X-API-Key` / Bearer subsystem keys. Errors return `{"detail": "..."}`.

| Area | Endpoints |
|---|---|
| Auth | `POST /api/auth/login`, `/logout`, `/change-password`; `GET /api/auth/me` |
| Overview | `GET /api/health`, `/api/overview`, `/api/topology` |
| Nodes | `GET /api/nodes`, `/api/nodes/{linux\|windows}`, `.../processes`, `POST .../processes/{pid}/kill` |
| Linux toolkit | `GET/POST /api/nodes/linux/systemd`, `.../systemd/action`, `/ports`, `/firewall`, `/automation`, `/updates`, `/users`, `/disk?path=` |
| Windows toolkit | `GET/POST /api/nodes/windows/services`, `.../services/action`, `/ports`, `/tasks`, `/tasks/action`, `/events`, `/firewall`, `/firewall/action`, `/startup`, `/updates` |
| Subsystems | `GET/POST /api/subsystems`; `GET/PATCH/DELETE /api/subsystems/{id}`; `POST .../rotate-key` |
| Blueprints | `GET/POST /api/blueprints`; `GET/DELETE /api/blueprints/{id}`; `POST .../deploy`; `POST /api/blueprints/from-subsystem/{sid}` |
| Deployments | `GET /api/deployments`; `GET /api/deployments/{id}`; `POST /api/deployments/{id}/rollback` |
| Secrets | `GET/POST /api/secrets`; `PATCH/DELETE /api/secrets/{id}` |
| Volumes | `GET/POST /api/volumes`; `DELETE /api/volumes/{id}`; `POST /api/volumes/{id}/backup` |
| Instances | `GET/POST /api/instances`; `GET/DELETE /api/instances/{id}`; `POST .../action`; `GET .../logs` |
| Services | `GET/POST /api/services`; `DELETE /api/services/{id}`; `POST .../test` |
| Health | `GET /api/health/checks`, `/api/health/incidents`; `PATCH /api/health/checks/{id}`; `POST .../run` |
| Alerts | `GET/POST /api/alerts/channels`; `PATCH/DELETE /api/alerts/channels/{id}`; `POST .../test`; `GET /api/alerts/deliveries` |
| Jobs & backups | `GET/POST /api/jobs`; `PATCH/DELETE /api/jobs/{id}`; `POST .../run`; `GET /api/job-runs`; `GET /api/backups`; `POST /api/backups/{id}/restore`; `DELETE /api/backups/{id}`; `GET /api/backups/{id}/download` |
| Files | `GET /api/files/defaults`, `/list`, `/read`, `/download`; `POST /api/files/write`, `/mkdir`, `/delete` |
| Events | `GET /api/events?limit=300` |
| Gateway | any method `/gw/{subsystem}/{service}/{path}` |
| Terminal | WebSocket `/ws/terminal?node=linux\|windows&root=0\|1&cols=&rows=` |

Launch with a secret injected as an environment variable:

```bash
# 1. store a secret (encrypted; the value is never returned again)
curl -b cookies.txt -H 'Content-Type: application/json' \
  -d '{"subsystem_id":"sub-xxxxxx","name":"API_TOKEN","value":"s3cr3t"}' \
  http://127.0.0.1:8080/api/secrets

# 2. launch an instance referencing its id
curl -b cookies.txt -H 'Content-Type: application/json' \
  -d '{"subsystem_id":"sub-xxxxxx","name":"api","node":"linux","image":"python:3.12-alpine","command":"python3 -m http.server 8000","cpu":0.25,"memory_mb":256,"port":8000,"publish_service":true,"secret_ids":["sec-xxxxxxxx"]}' \
  http://127.0.0.1:8080/api/instances
```

## Project layout

```
stratos-control-plane/
├── app/
│   ├── main.py            FastAPI app, routes, exception handlers, lifecycle
│   ├── cloud.py           subsystems, volumes, instances, services, probes, secret injection
│   ├── blueprints.py      built-in/custom blueprints, deploy, rollback
│   ├── secrets_store.py   encrypted write-only secrets
│   ├── crypto.py          Fernet vault key + encrypt/decrypt helpers
│   ├── health.py          health checks, incidents, self-healing worker
│   ├── alerts.py          alert channels, dispatch, delivery log
│   ├── scheduler.py       cron parser/worker, jobs, backups, restore
│   ├── node_extras.py     ports, firewall, timers/cron, tasks, events, updates, users, disk
│   ├── gateway.py         /gw reverse proxy
│   ├── terminal.py        Linux PTY + Windows line-mode WebSocket sessions
│   ├── files_api.py       Linux/Windows/root file operations
│   ├── linux_node.py      telemetry, processes, systemd
│   ├── windows_node.py    PowerShell adapter, services, supervised processes
│   ├── root_helper.py     privileged Docker + nsenter helper
│   ├── metrics_hub.py     telemetry sampler + in-memory history
│   ├── auth.py, db.py, audit.py, config.py
├── web/
│   ├── index.html
│   └── assets/            core.js, views.js, app.css, icons.svg, favicon.svg, fonts/, vendor/
├── scripts/               stratos.service (systemd template), reset_password.py
├── requirements.txt
├── run.sh
├── THIRD_PARTY_NOTICES.md
└── README.md
```

`data/` is created at runtime and is ignored by git. It holds `stratos.db`, `admin-password.txt`, `secrets.key`, `server.pid`, logs and `backups/`.

## Security model

Stratos is a **single-operator, full-control tool**: one admin account deliberately exposes powerful capabilities. Protect access accordingly.

- Admin password is stored in `data/admin-password.txt` (`0600`) and hashed with PBKDF2-SHA256 in SQLite. Sessions are random 256-bit tokens stored hashed, delivered as HttpOnly `SameSite=Lax` cookies. Login attempts are rate-limited per IP.
- Subsystem API keys are stored only as SHA-256 hashes, shown once and scoped to one subsystem. The gateway strips session cookies, API-key headers and `Authorization` before proxying.
- Inputs to Docker and PowerShell are validated, quoted or passed base64-encoded — never interpolated into a shell string.
- Secrets and alert credentials are encrypted at rest with `data/secrets.key` (`0600`). Back up that key with the database. A secret injected into a container/process is visible in that runtime's environment to anyone who can inspect processes on the host, as with any env var.
- **Linux root access**: the backend runs as an unprivileged user, but that user is in the `docker` group — already root-equivalent on the host. Explicit root operations (root terminal, root file mode, systemd actions, process-kill fallback, root backup jobs) use a short-lived privileged container that enters the host namespaces.
- **Windows Administrator**: Windows actions run as the Windows account visible to WSL. Anyone with Stratos access can control Windows services, tasks, firewall rules and files.
- **Transport**: the default bind is `127.0.0.1` over plain HTTP. If you bind elsewhere, put Stratos behind TLS and a strong password (or a private network such as Tailscale/WireGuard).
- **Not multi-tenant**: there is one admin login; subsystem API keys restrict gateway routes per subsystem but are not a full IAM system.
- Never commit `data/`, `*.key`, `*.db`, backups, `.env` files or logs. The included `.gitignore` covers these.

## Design notes & limits

- Local single-host cloud: subsystems are isolated networks/workspaces/quotas on one Linux + Windows pair, not remote regions or VMs.
- Windows instances are supervised PowerShell processes; they are not Windows containers or VMs. Linux container ports are published on loopback inside WSL and reachable from Windows through localhost forwarding.
- Gateway is HTTP-only and buffers responses (30 s timeout); WebSocket upgrade is not supported through `/gw`.
- Terminal: full PTY bash on Linux; line-mode PowerShell on Windows (no full-screen interactive console apps).
- Health checks probe from the Linux node. TCP/HTTP only. Auto-restart restarts the instance rather than repairing it in place. Intentionally stopped instances pause checks.
- Scheduler cron uses server local time; `run_command` has a 120 s timeout. Linux backup archives are stored in `data/backups/`; Windows zips are stored on the Windows host and are not downloadable through Stratos. Restores require attached running instances to be stopped. Database backups include a copy of `secrets.key`.
- Rollback/redeploy is destructive by design and replaces the subsystem rather than upgrading in place. Back up volumes first if you need runtime data. Rotating a secret only affects future launches.
- Toolkit tabs: Linux firewall and timers/cron are read-only views (edit rules in the root terminal); Windows firewall and Task Scheduler actions are live controls. Disk usage scans are capped at 25 s and cached briefly.
- Windows `Get-WinEvent` and `Get-HotFix` availability depends on the installed PowerShell/.NET version.

## Third-party components

Bundled frontend assets (xterm.js, xterm addon-fit, Lucide icons, Inter, JetBrains Mono) are distributed under their respective open-source licenses — see `THIRD_PARTY_NOTICES.md`. Python dependencies are installed from `requirements.txt` under their own licenses.
