# Stratos — Infrastructure Control Plane

[![CI](https://github.com/cwman402/stratos-control-plane/actions/workflows/ci.yml/badge.svg)](https://github.com/cwman402/stratos-control-plane/actions/workflows/ci.yml)
[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-blue.svg)](LICENSE)
[![Commercial license available](https://img.shields.io/badge/Commercial%20license-available-orange.svg)](LICENSING.md)
![Python](https://img.shields.io/badge/Python-3.10%2B-blue)

**One web interface for total control of your Linux and Windows machines, with services wired between them and AWS-style sub-systems you can create in seconds.**

Stratos is a self-hosted DevOps control plane that runs inside WSL2 and talks to both sides of your machine:

- **Linux node** (Ubuntu 24.04) — Docker via the Docker socket, real PTY bash, systemd, processes, files, and an opt-in **root shell / root file mode** through a short-lived privileged helper container.
- **Windows node** (Windows 11) — services, processes, files, and supervised PowerShell workloads through WSL interoperability (`powershell.exe`).
- **Cross-OS service fabric** — one HTTP gateway at `/gw/<subsystem>/<service>/` that routes to Linux containers and Windows processes, and probes every route from *both* operating systems.
- **Subsystems** — isolated “accounts” with their own Docker network/CIDR, Windows workspace, hard quotas, gateway routes and a hashed API key.
- **Discovery & Create** — scans the local Linux node (systemd services, Docker containers/images, desktop apps, snap/flatpak) and Windows node (services, installed programs) and launches any discovered item as a new subsystem or as an instance inside an existing one.
- **Blueprints & deployments** — one-click cross-OS stacks (Nginx, API + worker, Windows automation lab, or custom/imported JSON), deployment history and **rollback/redeploy** from the stored definition.
- **Secrets vault** — write-only values encrypted at rest, injected into Linux containers and Windows processes as environment variables at launch.
- **Health checks, self-healing & alerts** — scheduled HTTP/TCP probes per service, incident timeline, automatic instance restart after a failure threshold, and notifications to webhooks, Slack, Discord, Telegram or ntfy.
- **AI models (Colibri)** — discovers a local Colibri LLM runtime, registers its OpenAI/Anthropic-compatible gateway as a Stratos host service with streaming passthrough, and adds an **AI models** page for engine health, installed models, catalog fit, downloads and model switching.
- **Scheduler & backups** — cron-style jobs for volume/database backups, restarts, Docker hygiene, history cleanup and commands on either host, with run output and one-click restore.

![Stratos demo — UI tour](docs/screenshots/demo.gif)

![Stratos overview](docs/screenshots/overview.png)

More screenshots: [login](docs/screenshots/login.png) · [blueprints](docs/screenshots/blueprints.png) · [subsystems](docs/screenshots/subsystems.png) · [instances](docs/screenshots/instances.png) · [services](docs/screenshots/services.png) · [health checks](docs/screenshots/health.png) · [alerts](docs/screenshots/alerts.png) · [scheduler & backups](docs/screenshots/scheduler.png) · [secrets](docs/screenshots/secrets.png) · [Linux node](docs/screenshots/linux-node.png) · [Linux network](docs/screenshots/linux-network.png) · [Linux automation](docs/screenshots/linux-automation.png) · [Linux maintenance](docs/screenshots/linux-maintenance.png) · [Windows node](docs/screenshots/windows-node.png) · [Windows firewall](docs/screenshots/windows-network.png) · [Windows tasks](docs/screenshots/windows-tasks.png) · [Windows events](docs/screenshots/windows-maintenance.png) · [terminal](docs/screenshots/terminal.png)

---

## Demo seed

On first launch you can seed a disposable demo through the API: a `demo-cloud` subsystem (`172.30.1.0/24`) with an Nginx container on Linux, a supervised PowerShell HTTP echo process on Windows, both exposed through the gateway, plus an empty `sandbox` subsystem and an `app-data` Docker volume. Everything is removed cleanly from **Subsystems → Delete** with force teardown.

---

## Feature tour

### Mission control (Overview)
- Live host telemetry for both nodes: CPU, memory, disk, processes, uptime, IPs and sampling charts.
- Counts for subsystems, running instances, gateway services and verified cross-OS links.
- Interactive **service fabric** diagram (Linux ↔ Stratos gateway ↔ Windows) and recent audit feed.
- Quick actions and subsystem quota utilization.

### Subsystems (AWS-style sub-systems)
Create as many isolated environments as you like. Each one gets:

| Resource | Linux side | Windows side |
|---|---|---|
| Network / namespace | Docker bridge network `stratos-<id>` with its own CIDR (`172.30.x.0/24` or custom `/16`–`/28`) | Workspace `C:\ProgramData\Stratos\subsystems\<id>` |
| Identity | Subsystem ID `sub-xxxxxx` | same |
| Quota | vCPU, memory MB, instances, volumes — enforced at launch | counted at launch |
| Gateway auth | API key `stk_<id>_<secret>` (stored as SHA-256 only, shown once) | same key unlocks both Linux and Windows routes |

- Create with a name, description, color, optional CIDR and quotas.
- **Edit quotas** later (never below current usage).
- **Rotate API key** — old key is revoked immediately, new key shown once.
- **Delete** — empty subsystems delete directly; non-empty ones require a confirmed **tear down** that removes everything inside.

### Instances (compute)
**Linux containers** (real Docker containers on the subsystem network, published on `127.0.0.1:<port>` so Windows can reach them via `localhost`):
- Templates: Nginx web server, Python HTTP server, Alpine worker, Custom container (any image, optional `sh -c` command).
- Resource caps via `--cpus` and `--memory`, environment variables, optional volume + mount path.
- Optional gateway publishing: container port → host port → service route.
- Start / stop / restart / delete, live-ish log viewer, status reconciliation with Docker.

**Windows processes** (hidden PowerShell processes supervised by Stratos):
- Templates: **HTTP echo API** (built-in `TcpListener` listener returning JSON with service, host, instance, path and time) or **Custom PowerShell**.
- Launched detached through WMI and a bootstrap script (no console windows, stdout/stderr redirected to log files, PID tracked in the database).
- Environment variables, optional listen port (auto-assigned for the echo template), optional service publishing.
- Start / stop / restart / delete, log viewer; status reconciled with `Get-Process`.
- No hypervisor needed: this is process-level supervision, not a VM. CPU / memory values count against subsystem quotas but are not enforced by the Windows OS.

Every launch enforces subsystem quotas and duplicates are rejected. Deleting an instance removes its container/process and gateway service, but keeps volumes.

### Services & cross-OS gateway
- Each published instance becomes a named HTTP service. Routes live at:

  ```
  http://127.0.0.1:8080/gw/<subsystem-id>/<service-slug>/
  ```

- **Auth**: either a logged-in browser session or a subsystem API key:
  ```bash
  KEY="<your-subsystem-api-key>"
  curl -H "X-API-Key: $KEY" http://127.0.0.1:8080/gw/<subsystem-id>/<service-slug>/
  curl -H "X-API-Key: $KEY" http://127.0.0.1:8080/gw/<subsystem-id>/<service-slug>/hello?x=1
  # or: -H "Authorization: Bearer $KEY"
  ```
- The gateway proxies all HTTP methods (GET/POST/PUT/PATCH/DELETE/HEAD/OPTIONS), forwards bodies, query strings and headers, strips Stratos auth cookies, and returns `502/504/503` JSON errors when upstreams are down.
- Responses are streamed as they arrive (including `text/event-stream` SSE for LLM chat tokens). Read timeouts default to 300 s, raised to 1800 s for `/v1/*` and `/api/*` LLM routes (`STRATOS_GATEWAY_READ_TIMEOUT`, `STRATOS_GATEWAY_AI_READ_TIMEOUT`).
- **Reachability probes**: every service is tested from both nodes after registration and on demand:
  - **From Linux**: Linux targets via `127.0.0.1:<port>`, Windows targets via the Windows host IP (the default route of the WSL network, e.g. `ip route show default`).
  - **From Windows**: via `localhost:<port>` (WSL localhost forwarding works in both directions).
  - Each chip shows latency/status with the probe target and detail in its tooltip.
- **Register service** lets you attach a gateway route to any exposed instance that doesn't already have one (for example a Windows echo instance launched with publishing turned off).
- The dashboard's **Cross-OS links** count shows routes verified from the *other* operating system.

### AI models (Colibri)
- **Discovery & registration**: reads Colibri's `~/.local/share/colibri/setup.json` (gateway port and UI control port, gateway port + 790 by default) and, on startup or **Register service**, creates subsystem `ai`, a Linux `host` instance `colibri`, the `colibri` gateway service and a `/health` check with auto-restart. `STRATOS_COLIBRI_SUBSYSTEM`, `STRATOS_COLIBRI_GATEWAY_URL` and `STRATOS_COLIBRI_UI_URL` override discovery.
- **OpenAI-compatible route**: `/gw/<ai-subsystem-id>/colibri/v1/` proxies `/v1/models`, `/v1/chat/completions`, `/v1/completions`, `/v1/messages` and the other Colibri endpoints with streaming, tool calling and long generation timeouts. Use the subsystem API key (`Authorization: Bearer …` or `X-API-Key`) or a browser session.
- **AI models page** (`#/ai`): engine online/offline state, active model and tier, measured speed, queue/KV stats, host machine info, gateway/health-check registration, installed models with **Use GPU / Use RAM** switching, the catalog with per-tier fit estimates, and live download/switch jobs with cancel. **Start engine**, **Stop** and **Restart engine** drive the host process through `coli start --background --no-browser` / `coli stop`; stopping through Stratos pauses monitoring and keeps it stopped, while an unexpected crash is healed by the health check.
- **Control proxy**: catalog, download, switch and benchmark calls are proxied server-side to Colibri's loopback-only control server (`/api/ai/overview`, `/api/ai/models/*`, `/api/ai/measure`, `/api/ai/engine/action`), because those routes reject non-loopback or cross-origin browser calls.
- Host `kind=host` instances follow a local TCP listener, appear on **Instances** with host-process actions/logs, and are skipped by container/Docker cleanup.

### Storage
- **Linux volumes** are Docker volumes named `stratos-<subsystem>-<name>` with labels, attachable to containers on the same subsystem.
- **Windows volumes** are directories under `C:\ProgramData\Stratos\volumes\vol-…`, attachable to supervised Windows processes (the process starts in the folder and gets `STRATOS_VOLUME_PATH`).
- **Shared drive volumes** map a folder on a mounted Windows drive letter (for example a Tele2Drive/rclone 1 PB drive at `T:`) into both nodes: created at `<drive>:\Stratos\<subsystem>\<name>` on Windows and bind-mounted at `/mnt/<drive>/Stratos/<subsystem>/<name>` in WSL for Linux containers. WSL mounts the drive with `drvfs` on demand and remounts it if stale. Shared-drive volumes are usable by Linux containers and Windows processes; they are not archived by Stratos backups, and deleting the volume only removes the Stratos registration (data stays on the drive).
- Volumes count against the subsystem's volume quota. Delete an instance first to free an attached volume; volumes have no hard size cap (local driver / host directory).

### Boot recovery & desired state
- Every instance stores a persisted `desired_state`: launching or starting sets it to `running`; stopping sets it to `stopped`.
- On Stratos startup, a native recovery controller runs inside the control plane (no external cron needed): it starts desired-running Windows instances first (for example Tele2Drive), waits for Windows drive letters required by shared-drive volumes, mounts them into WSL, restarts drive-backed Linux containers so their bind mounts point at the real drive, and starts other desired-running instances.
- After boot, reconciliation continues every 30 s: crashed instances are restarted with exponential backoff, and if a required Windows drive disappears and returns, WSL is remounted and the affected containers are rebound automatically.
- Recovery status and last result are exposed at `GET /api/recovery`; recovery actions appear in Activity as `system.recover`.

### Blueprints & deployments
- **Built-in catalog**: *Cross-OS Starter* (Nginx + Windows echo API + volume + health checks), *Nginx Site*, *Linux API + Worker*, *Windows Automation Lab* (echo API + PowerShell heartbeat worker).
- **Deploy stack** creates a fresh subsystem in one action: Docker network, workspace, quotas, volumes, instances, gateway services and health checks. The new subsystem API key is shown once when the deploy finishes.
- If any step fails, everything created in that attempt is torn down automatically; the failed deployment stays in history with its error.
- **Deployment history** stores every definition and result. **Config** shows both JSON documents; **Roll back / Redeploy** tears down the subsystem and recreates it from the stored definition (runtime data since the deploy is lost; the API key changes).
- **Save subsystem as blueprint** captures volumes, instances, images/commands, env vars, gateway publishing and health settings from a live subsystem (secrets are never exported). **Import JSON** lets you define or paste a custom blueprint; it is validated before appearing in the catalog.
- Built-in blueprints cannot be deleted; custom blueprints can.

### Secrets vault
- Store tokens, passwords and API keys per subsystem. Values are encrypted with **Fernet (AES-128-CBC + HMAC)** using `data/secrets.key` (`0600`, generated on first use); SQLite only ever holds ciphertext.
- The API and UI are **write-only**: list responses contain name, description, timestamps, usage count and `••••••••`, never the value.
- **Attach secrets in Launch instance**: selected secrets are decrypted in memory and injected as environment variables named after the secret (explicit env vars override same-named secrets). Only secret IDs are stored on the instance row; values are baked into the container/process at launch, just like ordinary env vars. Restarting a Linux container keeps its original env; a Windows process restart re-reads its start script.
- **Rotate** changes the value (and description) for future launches; **Delete** removes it for future launches while running workloads keep their injected copy.
- Blueprints and subsystem exports never include secrets. Deleting a subsystem deletes its secrets.

### Health checks, self-healing & alerts
- Every service gets a health check automatically. Probes run from the Linux node every 5–3600 s (default 15 s):
  - **HTTP** — GET `path`, expected status (`2xx`, `200`, `2xx,3xx`, …), timeout 1–30 s.
  - **TCP** — connect to the published host/port.
- Tune interval, timeout, failure threshold (1–20), cooldowns and enable/disable per check. Each check shows last status, code, latency, last detail and consecutive failures; **Run now** probes immediately.
- **Incident timeline** records `service.down` when failures reach the threshold, `service.recovered` when probes succeed again, and auto-restart attempts (success or failure).
- **Self-healing**: when enabled, reaching the failure threshold asks Stratos to restart the instance (Docker restart on Linux; supervised start-script relaunch on Windows), bounded by the restart cooldown. Crashed containers/processes (`exited`, `failed`, `missing`) keep being probed so they can be healed; intentionally **stopped** instances are paused automatically and resume when started.
- **Alert channels**: generic webhook (JSON), Slack incoming webhook, Discord webhook, Telegram bot, ntfy topic. Subscribe to `all` or specific events: service down/recovered, auto-restart, job failed/succeeded, deployment succeeded/failed, rollback, backup restored.
- Channel credentials are encrypted with the same vault key and shown masked; editing keeps saved URL/token when fields are left blank. **Test** sends a real notification. The **delivery log** records every attempt with HTTP status or error — failed deliveries never disappear silently.
- Alerts fire automatically from health checks, the scheduler (job failures/successes) and blueprint deploy/rollback flows.

### Scheduler & backups
- **Cron jobs** (5-field: `minute hour day month weekday`, server local timezone) with presets and next-run preview. The worker fires each job at most once per minute and never overlaps runs of the same job. Every run (manual or scheduled) stores status, duration and output.
- **Job types**:
  - *Back up one volume* — Linux Docker volume → `.tar.gz` in `data/backups/`; Windows volume directory → `.zip` in `C:\ProgramData\Stratos\backups`.
  - *Back up all volumes* — every volume in every subsystem (one summary, errors listed).
  - *Back up Stratos database* — consistent SQLite backup plus a copy of `secrets.key` (needed to decrypt secrets in that backup).
  - *Restart an instance* — Linux stop/start or Windows process relaunch.
  - *Run a command* — bash on Linux (optional root via the privileged helper, optional working directory) or PowerShell on Windows, 120 s timeout.
  - *Clean up history* — trims audit events, job runs, incidents, alert deliveries and old deployment rows to configurable limits.
  - *Prune dangling Docker images* — `docker image prune -f`.
- **Backups list**: download Linux archives, restore (Linux or Windows), or delete. Restoring overwrites the volume's entire contents and is refused while a running instance is attached — stop or delete attached instances first. Every restore writes an audit event, a backup note and an alert (`backup.restore`).
- **Storage** rows also have a **Back up now** button for instant snapshots outside any schedule.
- Failed jobs raise `job.failed` alerts and open the run output automatically in the UI.

### Node toolkits (Linux & Windows tabs)
Every node page now has five tabs — **Overview**, **Services**, **Network & firewall**, **Automation**, **Maintenance** — loaded on demand and cached briefly:
- **Linux — Network & firewall**: listening TCP sockets with process/PID/exposure (root helper), UFW status/meta/rules (or iptables fallback). Read-only.
- **Linux — Automation**: systemd timers (next/left/last/passed/activates) and cron entries from `/etc/crontab`, `/etc/cron.d` and `/var/spool/cron/crontabs`.
- **Linux — Maintenance**: upgradable apt packages with security flags and reboot-required badge, top-level **disk usage analyzer** (`du` via root helper with path input and presets), and users/SSH-key overview (groups, sudo/docker membership, authorized_keys counts).
- **Windows — Network & firewall**: listening TCP sockets mapped to process names, firewall profiles (Domain/Private/Public with default actions) and inbound rules with search and **Enable/Disable** toggles.
- **Windows — Automation**: all scheduled tasks with state, search, **Run**, **Enable/Disable** against the real Task Scheduler.
- **Windows — Maintenance**: **Event Viewer** (System or Application log, errors only or errors + warnings, live re-query), startup programs (`Win32_StartupCommand`), and installed hotfixes (`Get-HotFix`).
- Mutating toolkit actions (task run/enable/disable, firewall rule enable/disable) are admin-only, confirmed in the UI where disruptive, and written to the audit log.

### Linux node — full access
- Telemetry, top processes, disks, IPs, Docker version and service status.
- **Systemd service control** (start / stop / restart) executed as root through the privileged helper.
- **Kill processes**; protected/kernel processes are guarded, and root-owned processes fall back to the privileged helper.
- **Terminal**: real PTY bash login shell. Toggle **Root shell** (with explicit confirmation) to get an unrestricted `root@host` shell by entering PID 1's namespaces from a short-lived `alpine:3.20` privileged container. Leaving the Terminal page ends the session and resets root mode.
- **Files**: browse the whole filesystem; toggle **Root mode** to read/write/delete as uid 0 (e.g. `/etc`, `/root`, other users' homes). System top-level directories and the project folder are protected from one-click deletion.
- **Toolkit tabs**: Network & firewall (listening ports via root helper, UFW/iptables rules), Automation (systemd timers + cron entries), Maintenance (apt upgrades, disk usage analyzer, users & SSH keys).
- **Windows-aware**: SSH, cron, Docker, whatever is on the host — you are in a shell with full privileges when root mode is on.

How the root helper works:
```
docker run --rm [--privileged --pid=host --net=host] alpine:3.20 \
  nsenter -t 1 -m -u -i -n -p -- <command>
```
The control plane itself runs as unprivileged user `cman`; only explicit root operations use the helper. This works because `cman` is in the `docker` group (which is already root-equivalent on Linux).

### Windows node — administrator control
- Telemetry via CIM/registry-free PowerShell: CPU, memory, all fixed disks, IPs, service/process counts, uptime.
- **Windows services** (310 on this host): filter, start, stop, restart with confirmations.
- **Processes**: top processes by cumulative CPU time, kill non-protected processes.
- **Terminal**: line-mode PowerShell on the real Windows host (`cd`, `clear`, `exit`, Ctrl+C; output streams back over WebSocket).
- **Files**: browse/edit/download/upload/delete files across drives (`C:\`, `D:\`, …) with Administrator rights. Delete protection covers drive roots, `C:\Windows`, `C:\Program Files*`, `C:\ProgramData\Stratos`, `C:\Users` and the Administrator profile.
- **Toolkit tabs**: Network & firewall (listening ports, firewall profiles + inbound rule toggles; searchable), Automation (Scheduled Tasks: run, enable, disable), Maintenance (Event Viewer, startup programs, installed hotfixes).

### Files (both nodes)
- Path breadcrumbs, new folder, multi-file upload (5 MB per file), download (6 MB cap), inline editor for text files (Ctrl/⌘+S to save), recursive delete with confirmation.
- Root mode on Linux; Administrator on Windows.
- Binary files are detected and offered as downloads instead of failing in the editor.

### Activity
Full audit trail with search and All / Success / Failed filters: sign-ins, subsystem and volume lifecycle, instance launches/actions, service registration and probes, systemd and Windows service actions, process kills and file writes/deletes.

### Command bar
`⌘K` / `Ctrl+K` — jump to any page, open a root shell, launch an instance, create a subsystem, register a service, change password, or sign out. Keyboard navigation with ↑/↓/Enter.

---

## Architecture

```
                         ┌──────────────────────────────────────────────┐
  Browser (Linux/Windows)│  Stratos web UI (vanilla JS + xterm.js)       │
   http://…:8080         │  Login · Overview · Subsystems · Instances …  │
                         └───────────────────────┬──────────────────────┘
                                                 │ HTTP / WebSocket (cookie session)
                         ┌───────────────────────▼──────────────────────┐
                         │  FastAPI control plane (Python 3.12)         │
                         │  auth · SQLite (WAL) · audit · metrics hub   │
                         │  gateway (/gw/…) · terminal · files API      │
                         └───────┬───────────────────────────────┬──────┘
                                 │                               │
              docker CLI / psutil│                               │ powershell.exe (WSL interop)
                                 ▼                               ▼
                 ┌─────────────────────────────┐   ┌────────────────────────────────┐
                 │  Linux node (WSL2 Ubuntu)   │   │  Windows host (Administrator)  │
                 │  Docker containers          │   │  Supervised PowerShell procs   │
                 │  Docker networks & volumes  │   │  Windows services & processes  │
                 │  systemd, files, bash PTY   │   │  Filesystem (C:, D:)           │
                 │  Root helper (Docker+nsenter)│  │  C:\ProgramData\Stratos\…      │
                 └─────────────────────────────┘   └────────────────────────────────┘
```

- **Backend**: Python, FastAPI, uvicorn, SQLite (stdlib), httpx, psutil. No ORM, no Node build step for the UI.
- **Frontend**: hand-crafted SPA (`web/assets/core.js`, `web/assets/views.js`, `app.css`) with bundled fonts (Inter, JetBrains Mono), xterm.js 5.5 + fit addon, and a local SVG icon sprite generated from Lucide.
- **State**: `data/stratos.db` (users, sessions, subsystems, instances, volumes, services, events). API keys and passwords are stored hashed (SHA-256 for API keys, PBKDF2-SHA256 for the admin password). Sessions are random 256-bit tokens, stored hashed, delivered as an HttpOnly `SameSite=Lax` cookie.
- **Docker labeling**: every resource carries `stratos.managed=true` plus subsystem/instance/volume labels so `docker ps --filter label=stratos.managed=true` finds all Stratos resources.

### Project layout

```
stratos/
├── app/
│   ├── main.py            FastAPI app, routes, exception handlers
│   ├── core logic:
│   │   ├── cloud.py       subsystems, volumes, instances, services, probes, secret injection
│   │   ├── blueprints.py  built-in/custom blueprints, deploy, rollback
│   │   ├── crypto.py      Fernet vault key + encrypt/decrypt helpers
│   │   ├── secrets_store.py encrypted write-only secrets
│   │   ├── health.py      health checks, incident timeline, self-healing worker
│   │   ├── alerts.py      alert channels, dispatch, delivery log
│   │   ├── scheduler.py   cron parser/worker, jobs, backups, restore
│   │   ├── node_extras.py ports, firewall, timers/cron, tasks, events, updates, users, disk
│   │   ├── gateway.py     /gw reverse proxy (streaming, long AI timeouts)
│   │   ├── colibri.py     Colibri local-LLM discovery, host service, control proxy
│   │   ├── terminal.py    Linux PTY + Windows line-mode WebSocket sessions
│   │   ├── files_api.py   Linux/Windows/root file operations
│   │   ├── linux_node.py  telemetry, processes, systemd
│   │   ├── windows_node.py PowerShell adapter, services, supervised processes
│   │   ├── root_helper.py privileged Docker + nsenter helper
│   │   ├── metrics_hub.py background telemetry sampler + history
│   │   ├── auth.py, db.py, audit.py, config.py
├── web/
│   ├── index.html
│   └── assets/            core.js, views.js, app.css, icons.svg, fonts/, vendor/
├── data/                  runtime: SQLite DB, admin password, demo keys, logs, pid,
│                          secrets.key (vault key), backups/ (Linux archives + DB backups)
├── docs/screenshots/      UI captures
├── scripts/               stratos.service (systemd), reset_password.py (lockout recovery)
├── requirements.txt
├── run.sh
└── README.md
```

---

## Running it

### Quick start
```bash
git clone https://github.com/cwman402/stratos-control-plane.git
cd stratos-control-plane
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh                      # http://127.0.0.1:8080
# or in the background:
nohup ./run.sh > data/server.log 2>&1 & echo $! > data/server.pid
```

- `run.sh` picks `$PYTHON`, then `.venv/bin/python` or `venv/bin/python` if present, otherwise `python3`.
- On first launch Stratos generates an admin password at `data/admin-password.txt` (mode `0600`), or uses `STRATOS_ADMIN_PASSWORD`. You can change it from the avatar menu → **Change password** (revokes other sessions and updates the password file). If the database hash and that file ever get out of sync or you are locked out, reset it from the shell:
  ```bash
  .venv/bin/python scripts/reset_password.py            # re-apply the password in data/admin-password.txt
  .venv/bin/python scripts/reset_password.py 'new-pass' # set a specific password
  ```
  Reset revokes all sessions and needs no restart.
- To expose Stratos on your LAN or Tailscale, set `STRATOS_HOST=0.0.0.0` — **only do this behind TLS / a trusted network**. The default `127.0.0.1` plus WSL localhost forwarding already lets your Windows browser use `http://localhost:8080`.

### Optional always-on service
A ready unit is in `scripts/stratos.service`:
```bash
sudo cp scripts/stratos.service /etc/systemd/system/stratos.service
sudo systemctl daemon-reload && sudo systemctl enable --now stratos
```

### Configuration
| Variable | Default | Purpose |
|---|---|---|
| `STRATOS_HOST` | `127.0.0.1` | Bind address |
| `STRATOS_PORT` | `8080` | Port |
| `STRATOS_ADMIN_USERNAME` | `admin` | Initial admin username |
| `STRATOS_ADMIN_PASSWORD` | generated | Initial password (overrides file; existing users are not overwritten) |
| `STRATOS_DATA_DIR` | `./data` | SQLite DB, password file, state |
| `STRATOS_COLIBRI_SUBSYSTEM` | `ai` | Subsystem that owns the Colibri host service |
| `STRATOS_COLIBRI_GATEWAY_URL` | from `setup.json` | Override the local Colibri gateway URL |
| `STRATOS_COLIBRI_UI_URL` | from `setup.json` | Override the Colibri UI/control server URL |
| `STRATOS_GATEWAY_READ_TIMEOUT` | `300` | Gateway read timeout (seconds) for ordinary services |
| `STRATOS_GATEWAY_AI_READ_TIMEOUT` | `1800` | Gateway read timeout (seconds) for `/v1/*` and `/api/*` routes |

### Requirements
- Linux with Docker daemon reachable by the running user (member of `docker` group) — required for subsystems, containers, volumes and the root helper.
- WSL2 with Windows interoperability and an **Administrator** Windows account for full Windows control (services, files, supervised processes). Without it the Windows node shows offline and Windows actions fail cleanly.
- `curl` on Linux for fast probes (falls back to urllib if absent), PowerShell 5.1+ on Windows.

### API quick reference
All `/api/*` routes except `/api/health` and `/api/auth/login` require the session cookie. Request bodies are JSON; errors return `{"detail": "..."}`.

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/auth/login`, `/api/auth/logout`, `/api/auth/change-password` | Session lifecycle |
| GET | `/api/auth/me`, `/api/health`, `/api/overview`, `/api/topology` | Identity, health, dashboard, fabric graph |
| GET | `/api/nodes`, `/api/nodes/{linux\|windows}` | Node telemetry |
| GET | `/api/nodes/{node}/processes?limit=12` | Top processes |
| POST | `/api/nodes/{node}/processes/{pid}/kill` | Kill a process |
| GET/POST | `/api/nodes/linux/systemd`, `/api/nodes/linux/systemd/action` | List / control systemd units (`start\|stop\|restart\|enable\|disable`) |
| GET/POST | `/api/nodes/windows/services`, `/api/nodes/windows/services/action` | List / control Windows services |
| GET/POST | `/api/subsystems` | List / create (returns API key once) |
| GET/PATCH/DELETE | `/api/subsystems/{id}` (`?force=true` to tear down) | Inspect / edit quotas / delete |
| POST | `/api/subsystems/{id}/rotate-key` | Rotate and reveal new API key |
| GET/POST/DELETE | `/api/volumes`, `/api/volumes/{id}` | Volumes |
| GET/POST | `/api/instances`, `/api/instances/{id}/action`, `/api/instances/{id}/logs` | Instances |
| GET/POST | `/api/discovery`, `/api/discovery/launch` | Scan OS services/apps and launch a discovered item as a subsystem or instance |
| GET/POST/DELETE | `/api/services`, `/api/services/{id}`, `/api/services/{id}/test` | Gateway services and probes |
| GET | `/api/events?limit=300` | Audit log |
| GET/POST | `/api/blueprints`, `/api/blueprints/{id}`, `/api/blueprints/{id}/deploy` | Blueprint catalog, custom JSON, deploy to a new subsystem |
| POST | `/api/blueprints/from-subsystem/{sid}` | Save a live subsystem as a custom blueprint |
| GET/POST | `/api/deployments`, `/api/deployments/{id}/rollback` | Deployment history and rollback/redeploy |
| GET/POST/PATCH/DELETE | `/api/secrets`, `/api/secrets/{id}` | Write-only encrypted secrets (values never returned) |
| GET | `/api/health/checks`, `/api/health/incidents` | Health checks and incident timeline |
| PATCH/POST | `/api/health/checks/{id}`, `/api/health/checks/{id}/run` | Configure / probe now |
| GET/POST/PATCH/DELETE | `/api/alerts/channels`, `/api/alerts/channels/{id}`, `/test` | Alert channels, testing, delivery log (`/api/alerts/deliveries`) |
| GET/POST/PATCH/DELETE | `/api/jobs`, `/api/jobs/{id}`, `/api/jobs/{id}/run`, `/api/job-runs` | Scheduled jobs and runs |
| GET/POST/DELETE | `/api/backups`, `/api/volumes/{id}/backup`, `/api/backups/{id}/restore`, `/download` | Backups and restore |
| GET | `/api/recovery` | Native boot recovery status, last result and drive state |
| GET | `/api/nodes/linux/ports`, `/firewall`, `/automation`, `/updates`, `/users`, `/disk?path=` | Linux toolkit |
| GET/POST | `/api/nodes/windows/ports`, `/tasks`, `/tasks/action`, `/events`, `/firewall`, `/firewall/action`, `/startup`, `/updates`, `/drives` | Windows toolkit |
| GET | `/api/files/defaults`, `/list`, `/read`, `/download` | Files |
| POST | `/api/files/write`, `/mkdir`, `/delete` | File mutations (`root:true` for Linux root mode) |
| WS | `/ws/terminal?node=linux\|windows&root=0\|1&cols=&rows=` | Terminals |
| GET | `/api/ai/overview` | Colibri engine health, gateway/control reachability, registration and model state |
| POST | `/api/ai/register`, `/api/ai/engine/action` | Register the AI host service / `start\|stop\|restart` the Colibri engine |
| POST | `/api/ai/models/use`, `/api/ai/models/download`, `/api/ai/models/jobs/{id}/cancel`, `/api/ai/measure` | Switch model, download catalog model, cancel job, re-measure the machine |
| GET | `/api/ai/models/search?q=`, `/api/ai/models/files?repo=` | Hugging Face GGUF search / variants through the Colibri control server |
| ANY | `/gw/{subsystem}/{service}/{path}` | Unified gateway (session or `X-API-Key`) — streams responses, long timeout on `/v1/*` |

Example — launch an instance with a secret injected as an env var:
```bash
# 1. store a secret (encrypted; the value is never returned again)
curl -b cookies.txt -H 'Content-Type: application/json' \
  -d '{"subsystem_id":"sub-xxxxxx","name":"API_TOKEN","value":"s3cr3t"}' \
  http://127.0.0.1:8080/api/secrets
# 2. launch and reference its id
curl -b cookies.txt -H 'Content-Type: application/json' \
  -d '{"subsystem_id":"sub-xxxxxx","name":"api","node":"linux","image":"python:3.12-alpine","command":"python3 -m http.server 8000","cpu":0.25,"memory_mb":256,"port":8000,"publish_service":true,"secret_ids":["sec-xxxxxxxx"]}' \
  http://127.0.0.1:8080/api/instances
# 3. deploy a built-in stack as a new subsystem (returns the new API key once)
curl -b cookies.txt -H 'Content-Type: application/json' \
  -d '{"subsystem_name":"my-stack"}' \
  http://127.0.0.1:8080/api/blueprints/bp-builtin-cross-os-starter/deploy
```

---

## Security model (read this)

Stratos is designed as a **single-operator, full-control local admin tool**. It deliberately exposes powerful capabilities behind one login.

- **Strong points**: admin password stored in `data/admin-password.txt` (`0600`) and hashed with PBKDF2-SHA256 in SQLite; hashed session tokens in HttpOnly `SameSite=Lax` cookies; login rate limiting per IP; API keys stored only as hashes, shown once, scoped to one subsystem; gateway strips session cookies before proxying; every Docker/PowerShell argument is validated/quoted and scripts are passed encoded, never interpolated into a shell string.
- **Vault encryption**: secrets and alert-channel credentials are Fernet-encrypted with `data/secrets.key` (`0600`, generated automatically). Back up that key together with the SQLite database — without it those values cannot be decrypted. Secret values are never returned by the API after saving; they are only decrypted in memory at launch or alert-send time. Note that a secret injected into a container/process is part of that runtime's environment (visible to anyone who can inspect the container or process on the host), just like any environment variable.
- **Self-healing & scheduler powers**: auto-restart, scheduler `run_command` jobs (with optional root on Linux), Windows Task Scheduler, firewall and service controls all run with the same privileges as the rest of Stratos. Changes are confirmed in the UI and recorded in the Activity log.
- **Root on Linux**: the backend user belongs to the `docker` group. That is already root-equivalent on the host; Stratos turns it into explicit, audited features: root terminal, root file mode, systemd actions, process-kill fallback. Only use this on a machine you control.
- **Windows Administrator**: Windows actions run as the Administrator account visible to WSL. Anyone with Stratos access can control Windows services and files.
- **No TLS**: the default is `127.0.0.1` plain HTTP. If you bind to another interface, put it behind a TLS reverse proxy or private network (e.g. Tailscale) and use a strong password.
- **Not multi-tenant**: there is one admin account and all subsystems share the same two nodes. Subsystem API keys restrict gateway access per subsystem; they are not a full IAM system.
- **File and terminal access is intentionally unrestricted** within OS permissions (plus root mode on Linux). Deleting protected system paths is blocked in the Files UI/API, but a root shell can still do anything you type.

---

## Design notes & current limits

- **Local single-host cloud** — “sub-systems” are isolated networks/workspaces/quotas on this Linux+Windows pair, not remote regions or VMs. Auto CIDR allocation uses `172.30.1.0/24`, `.2.0/24`, … and avoids overlap with existing subsystems.
- **Windows processes are supervised PowerShell processes**, not Windows containers or VMs. The built-in echo API is a real HTTP server; custom commands can be any long-running or one-shot PowerShell. CPU/memory are quota units, not OS-enforced caps.
- **Gateway is HTTP-only**; it assumes upstreams speak HTTP. A service handling another protocol can still be published and started, but probe/gateway requests will fail. Responses are streamed (including SSE); read timeouts default to 300 s, or 1800 s for `/v1/*` and `/api/*` LLM routes.
- **AI models / Colibri**: Colibri is an optional external runtime on the Linux host — Stratos manages its registration, health check, gateway route, control proxy and `coli` start/stop, but does not install models itself. Model switching restarts the Colibri engine (in-flight requests are interrupted); stopping via Stratos sets desired state stopped so health auto-restart does not bring it back until you press **Start engine**.
- **Terminal on Windows is line-mode** (no interactive full-screen console apps like `vim`/`top` over the pipe); Linux is a full PTY.
- **Linux container ports are published on `127.0.0.1`** inside WSL2. Windows reaches them via `localhost`; they are not exposed to the LAN.
- **Volumes have no hard size limit**; quota `quota_volumes` counts volumes, and Docker reports no size until written.
- **File transfers**: 5 MB upload limit, 6 MB download limit, 512 KB text preview, text content truncated to the newest 300–2000 log lines. Windows file reads are loaded through PowerShell stdout.
- **Orphan cleanup**: instance deletion removes containers/processes, services, health checks and Windows instance directories. If the process crashes mid-launch a labeled Docker container or directory may need manual cleanup (all managed Linux resources carry `stratos.managed=true`).
- **Blueprints & rollback**: rollback/redeploy is destructive by design — it tears down the subsystem and recreates it from the stored definition, so runtime data written after the original deploy is lost (back it up first) and the gateway API key changes. Blueprints create new subsystems rather than upgrading an existing one in place.
- **Secrets rotation**: rotating a secret affects future launches; already-running containers/processes keep the value they started with (a Windows process restart re-reads its start script, a Linux container restart keeps its original env). Delete and relaunch to pick up a rotated value.
- **Health checks** probe from the Linux node using the published port; TCP/HTTP only. `auto-restart` restarts the whole instance, not in-place repair. Checks are paused for intentionally stopped instances.
- **Scheduler/backups**: cron uses server local time; jobs run at most once per minute; `run_command` has a 120 s timeout. Linux backups are `.tar.gz` archives under `data/backups/` (6 MB download cap is only for Files, backups stream via their own endpoint); Windows zips stay in `C:\ProgramData\Stratos\backups` and are not downloadable through Stratos. Restoring requires stopping attached instances first. Database backups include a copy of `secrets.key`; protect `data/backups/` accordingly.
- **Node toolkits**: ports, timers/cron, users/SSH, packages and disk usage are read-only views; firewall mutation is Windows-only via rule enable/disable (UFW editing is done in a root terminal). Windows Scheduled Tasks with unknown authors/paths still run as whatever account Windows configured. Disk usage on very large folders can take several seconds (25 s scan limit) and is cached for 25 s.
- **Docker group caveat** and **single admin account** as above.

Built for this machine: Ubuntu 24.04.5 LTS on WSL2 (Docker 29.10, Python 3.12) + Windows 11 (Build 26300, PowerShell 5.1).

---

## License

Stratos is **source-available** under the [PolyForm Noncommercial License 1.0.0](LICENSE):

- **Free** for personal use, hobby projects, study, evaluation, and noncommercial organizations (charities, schools, public research, government, etc.).
- **Commercial use requires a paid license** — for example running Stratos in a company, hosting client workloads, white-labeling, reselling, or bundling it in a product.

See [LICENSING.md](LICENSING.md) for the plain-language summary and commercial contact details. Releases up to and including **v1.2.0** were published under the MIT License and remain MIT for anyone who obtained them; later versions are covered by the PolyForm Noncommercial License.
