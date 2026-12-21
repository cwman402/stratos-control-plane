# Stratos — Infrastructure Control Plane

**One web interface for your Linux and Windows machines: run containers and processes, publish services across both systems, build Docker images from Git, search logs, and create AWS-style sub-systems with quotas, API keys, secrets, health checks, SSO and scheduled/offsite backups.**

Stratos is a self-hosted DevOps control plane built for a Linux host plus a Windows host reachable through WSL interoperability. It is a single FastAPI process backed by SQLite, with a dependency-free web UI, a stdlib-only CLI and an MCP server for AI agents. It is released under the **MIT License** (see [License](#license)).

## Highlights

- **Mission control** — live CPU / memory / disk telemetry with persisted 1h / 6h / 24h history, process counts, service-fabric map, subsystem quota usage and audit feed for both nodes.
- **Subsystems** — isolated “accounts”, each with its own Docker bridge network, Windows workspace, hard quotas (vCPU, memory, instances, volumes), gateway routes and a hashed API key.
- **Blueprints & deployments** — one-click cross-OS stacks, custom JSON blueprints, “save subsystem as blueprint”, deployment history and rollback/redeploy. Instance images can reference a build with `{{build:<name>}}`.
- **Instances** — Docker containers on Linux and supervised PowerShell processes on Windows, with start / stop / restart, logs and health checks.
- **Git builds & pipelines** — connect a Git repository and Dockerfile, build versioned images (`stratos/<name>:vN`) from the UI, GitHub push webhooks (HMAC) or CI tokens, and optionally auto-deploy a blueprint as a fresh versioned subsystem after every successful build.
- **Cross-OS gateway** — every published instance gets a route at `/gw/<subsystem>/<service>/`, authenticated by session or subsystem API key, and is probed from both Linux and Windows.
- **Secrets vault** — write-only encrypted values injected into workloads as environment variables at launch.
- **Health checks, self-healing & alerts** — scheduled HTTP/TCP probes, incident timeline, automatic restarts, and notifications to webhooks, Slack, Discord, Telegram or ntfy.
- **Scheduler & backups** — cron-style jobs for volume and database backups, restores, restarts, Docker cleanup, history cleanup and commands on either host.
- **Offsite backups** — scheduled `restic` (encrypted, deduplicated snapshots with automatic repository init and retention/prune) or `rclone` copies of `data/backups` or custom absolute paths to S3/B2/R2/SFTP/WebDAV/any remote.
- **Logs & search** — background log shipper indexes workload and build logs (7-day retention), with a Logs page for substring search, node/source/time filters and optional Loki forwarding.
- **Prometheus metrics & Grafana** — `/metrics` endpoint with about 40 metric families, optional bearer token, persisted node history, and an example Prometheus + Loki + Grafana stack in `examples/monitoring/`.
- **Remote access & SSO** — GitHub OAuth login with a username allowlist, Tailscale Serve for tailnet-only HTTPS on a dedicated port, and Caddyfile generation/validation for a public domain.
- **Deep Linux & Windows control** — services/systemd, processes, terminals, files, listening ports, firewalls, systemd timers/cron, Task Scheduler, Windows Event Viewer, startup items, package/hotfix inventory, users/SSH keys and disk usage.
- **CLI & MCP server** — operate Stratos from a terminal or expose 24 tools to MCP-compatible AI clients (OpenCode, Claude Desktop, Cursor, …) with the stdlib-only scripts in `cli/`.
- **Audit trail** — launches, actions, probes, root operations, file writes, secret rotations, deployments, job runs, builds, access changes and alert deliveries are recorded.

## Architecture

```
 Browser
    │ HTTP + WebSocket (cookie session)
    ▼
 Stratos control plane (FastAPI + SQLite)
    ├── Docker CLI / psutil ──► Linux host
    │                            containers, networks, volumes, systemd, files,
    │                            bash PTY, privileged root helper (Docker + nsenter),
    │                            git + docker build, restic/rclone, tailscale/caddy CLI
    └── powershell.exe (WSL interop) ──► Windows host
                                 supervised PowerShell processes, services, tasks,
                                 firewall, event log, files, processes
```

- **Backend**: Python 3.10+, FastAPI, uvicorn, SQLite (stdlib), httpx, psutil, cryptography. Prometheus exposition and the CLI/MCP client are stdlib-only.
- **Frontend**: vanilla JS SPA with bundled xterm.js, Inter and JetBrains Mono; no Node build step.
- **Grouping model**: a subsystem maps to a Docker network on Linux and a workspace folder on Windows; instances, volumes, services, secrets, health checks, builds and deployments reference it.

## Requirements

- Linux host with **Docker** reachable by the user running Stratos (member of the `docker` group) — required for subsystems, containers, volumes, backups, builds and the privileged root helper.
- Python 3.10+ and `pip`.
- **For the Windows node**: WSL2 with Windows interoperability enabled and a Windows account with Administrator rights. Without it the Windows node shows offline and Windows actions fail cleanly.
- `curl` on Linux for fast probes and health checks; PowerShell 5.1+ on Windows.
- Optional: `git` (for Git builds — `docker build` is already provided by Docker), `restic` and/or `rclone` (for offsite backups), `caddy` (Caddyfile validation), `tailscale` (Tailscale Serve).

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
| `STRATOS_DATA_DIR` | `./data` | SQLite DB, password file, vault key, logs, PID, backups, builds, Caddyfile |
| `STRATOS_PUBLIC_URL` | unset | External base URL of Stratos (for example `https://stratos.example.com`), used to build the GitHub OAuth callback URL behind a reverse proxy |
| `STRATOS_METRICS_TOKEN` | unset | When set, `/metrics` requires `Authorization: Bearer <token>` (or `?token=<token>`) |
| `STRATOS_LOKI_URL` | unset | When set (for example `http://127.0.0.1:3100`), new indexed log lines are also pushed to Loki's `/loki/api/v1/push` |
| `STRATOS_GITHUB_OAUTH_BASE` | `https://github.com` | Override GitHub OAuth web base (testing/mock or GitHub Enterprise) |
| `STRATOS_GITHUB_API_BASE` | `https://api.github.com` | Override GitHub API base used to read the signed-in username |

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
- A Linux instance image may be the placeholder `{{build:<name>}}`. On deploy, Stratos replaces it with the latest successful image tag of the build named `<name>`; if that build has never succeeded, deploy is refused with a clear error.
- **Roll back / Redeploy** tears down the deployment's subsystem and recreates it from the stored definition. This is destructive: runtime data written since the deploy is lost and the gateway API key changes.

### Git builds & pipelines

The **Builds** page turns a Git repository plus Dockerfile into versioned images and, optionally, versioned deployments.

- **Create a build**: name (lowercase letters, numbers, hyphens), repository URL (`https://`, `http://`, `ssh://`, `git@host:owner/repo` or `file://`), branch/ref, Dockerfile path and build context (both relative to the repository and unable to escape it), plus an optional blueprint and subsystem prefix for automatic deployment.
- **Build now**: Stratos clones the repository (`git clone --depth 1 --branch <ref>`), records the commit SHA, then runs:
  `docker build -t stratos/<name>:vN -f <dockerfile> <context>` and retags it as `stratos/<name>:latest`.
  Clone timeout is 240 s and `docker build` timeout is 900 s. Build logs (tail ~9 KB) are kept with the build and also indexed for log search under `build:<name>`.
- **Webhooks**: every build has a webhook URL `https://<stratos>/api/hooks/github/<build-id>` and a webhook secret shown once at creation (and again after rotation).
  - **GitHub repository webhook**: Settings → Webhooks → Add webhook. Payload URL = the webhook URL, Content type = `application/json`, Secret = the build secret, event = push. Stratos verifies `X-Hub-Signature-256` (HMAC-SHA256) and ignores pushes to other branches; GitHub `ping` events are answered.
  - **GitHub Actions or any CI**: send `X-Stratos-Token: <build secret>` with `Content-Type: application/json` and a body such as `{"ref":"refs/heads/main"}`. See `examples/github-actions/stratos-deploy.yml`.
  - **Rotate webhook secret** invalidates the old secret immediately.
- **Automatic deployment**: link a blueprint to the build. After each successful build, Stratos deploys a brand-new subsystem named `<prefix>-vN` (prefix defaults to the blueprint name; N is derived from the blueprint's deployment count and skips existing names) with the new image tag — existing subsystems keep running. Only one deployment is in flight per build; a failed deploy is recorded on the build without losing the built image.
- **Private repositories** use the Linux host's git credentials/SSH agent; Stratos does not store Git credentials.
- Build events (`build.succeeded`, `build.failed`) can be subscribed to in **Alerts**; build creation, edits, rotations and deployments appear in **Activity**.

> Build pipelines execute `docker build` with the Docker daemon's privileges, and Dockerfiles can run arbitrary build steps with network access. Treat build configuration and webhook secrets as trusted-operator capabilities.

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
- Select secrets in **offsite backup jobs** for `RESTIC_PASSWORD` or provider credentials (see below).
- Rotating changes the value for future launches; running workloads keep the value they started with.
- Blueprints and exports never include secrets. Deleting a subsystem deletes its secrets.

> **Back up `data/secrets.key` with your database.** Without that key, stored secrets, alert-channel credentials, OAuth settings and build webhook secrets cannot be decrypted.

### Health checks, self-healing & alerts

- Every service gets a health check automatically. Probes run from the Linux node on each check's interval (5–3600 s):
  - **HTTP**: GET path, expected status such as `2xx`, `200` or `2xx,3xx`.
  - **TCP**: attempt a connection to the published port.
- Configure timeout, failure threshold, restart cooldown and enabled state per check; **Run now** probes immediately.
- After the failure threshold, Stratos records a `service.down` incident, sends alerts and (if enabled) restarts the instance, bounded by the cooldown. Recovery records `service.recovered`.
- Crashed instances (`exited`, `failed`, `missing`) keep being probed so they can be healed. Intentionally stopped instances pause monitoring and reset when started.
- **Alert channels**: generic webhook (JSON), Slack incoming webhook, Discord webhook, Telegram bot, ntfy topic. Subscribe to all events or specific ones: service down/recovered, auto-restart, job failed/succeeded, deployment succeeded/failed/rollback, backup restored, build succeeded/failed.
- Credentials are encrypted with the vault key and shown masked; the delivery log records every attempt and failure.

### Scheduler & backups

- 5-field cron expressions (`minute hour day month weekday`) in the server's local timezone, with presets and next-run preview. Runs at most once per minute; the same job never overlaps itself.
- Job types:
  - Back up one volume (Linux `.tar.gz` under `data/backups/`; Windows `.zip` under `C:\ProgramData\Stratos\backups`).
  - Back up all volumes.
  - Back up the SQLite database plus a copy of `secrets.key`.
  - Restart an instance.
  - Run a command: bash on Linux (optionally as root via the privileged helper) or PowerShell on Windows; 120 s timeout.
  - Offsite backup with `restic` or `rclone` (see [Offsite backups](#offsite-backups-restic--rclone)).
  - Clean up old events, job runs, incidents, alert deliveries and deployment rows.
  - Prune dangling Docker images.
- Manual **Run now**, per-run output viewer, enable/disable, and a backups list with download (Linux), restore (Linux and Windows) and delete.
- Restores overwrite the entire volume and are refused while a running instance is attached. Every restore records a backup note and raises an alert.
- Storage rows also offer **Back up now** for immediate snapshots.

### Offsite backups (restic / rclone)

Add an **Offsite backup** job in **Scheduler** to copy local backups or any chosen paths off the machine.

1. Under **Secrets**, create the values the tool needs. Secret names become environment variables:
   - For `restic`: a password secret (any valid env name, for example `RESTIC_PASSWORD`) selected as the job's **restic password secret**.
   - For S3/B2/R2/SFTP/WebDAV and friends: `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION`, `RESTIC_REPOSITORY`-style target in the job field, or rclone's `RCLONE_CONFIG_<REMOTE>_*` variables (for example `RCLONE_CONFIG_S3_TYPE=s3`, `RCLONE_CONFIG_S3_PROVIDER=AWS`, `RCLONE_CONFIG_S3_ACCESS_KEY_ID=…`, `RCLONE_CONFIG_S3_SECRET_ACCESS_KEY=…`, `RCLONE_CONFIG_S3_ENDPOINT=…`). Select them under **Extra environment secrets**.
2. Configure the job:
   - **Tool**: `restic` or `rclone`.
   - **Target**: a restic repository (for example `s3:https://s3.us-east-1.amazonaws.com/<bucket>/stratos` or `/mnt/backup/restic`) or an rclone destination (for example `s3:<bucket>/stratos-backups` or `/mnt/backup/rclone`).
   - **restic password secret** (restic only): passed as `RESTIC_PASSWORD`.
   - **Extra environment secrets**: injected into the tool's environment for that run.
   - **Paths to back up**: one absolute path per line, up to 20, no `..`. Default: `data/backups`.
   - **restic keep_last**: `0` disables forgetting; otherwise run `forget --keep-last N --prune` (0–365, default 14).
3. The job runs on the Linux host on schedule or via **Run now**. Failure aborts the job run with the tool's stderr in the run output.

Behaviour details:

- **restic**: probes the repository first (`restic cat config`) and runs `restic init` automatically if it is not initialized, then `backup <paths> --tag stratos` and optionally `forget --keep-last N --prune`. Timeout 600 s per command (init 180 s).
- **rclone**: copies each configured path to `<target>/<basename>` with `rclone copy` (non-destructive; existing files at the destination are updated, unrelated files are left alone). Timeout 600 s per path.
- `restic` and `rclone` must be installed on the Linux host on `PATH`, in `~/.local/bin`, `~/bin`, `<project>/bin` or `/usr/local/bin`.
- The default source is `data/backups` (Linux volume/database backup archives). Windows volume zips stay on the Windows host under `C:\ProgramData\Stratos\backups` and are not included unless you configure an accessible path.

### Logs & log search

Stratos ships a lightweight background log indexer:

- Every ~8 seconds it reads the last 300 lines of each managed Linux container (`docker logs --tail 300 --timestamps`) and indexes new lines; every ~20 seconds it polls managed Windows processes. Build logs are indexed when a build finishes.
- Lines are deduplicated by fingerprint, kept for **7 days** (pruned every 30 minutes) and searchable under **Logs** by substring, node, source, time window (15 min – 7 days) and optional 5-second auto-refresh. Matching text is highlighted.
- API: `GET /api/logs/search?q=&node=&source=&instance_id=&subsystem_id=&limit=&minutes=` (limit 1–300, minutes 1–10080) and `GET /api/logs/sources`. Sources include `instance:<id>`, `build:<name>` and Windows process logs.
- **Loki forwarding**: set `STRATOS_LOKI_URL` (for example `http://127.0.0.1:3100`). New indexed lines are pushed to `<STRATOS_LOKI_URL>/loki/api/v1/push` with labels `job="stratos"`, `node`, `source`, `stream`, plus `instance` (instance name) and `subsystem` (subsystem id) for workloads. Local indexing and search are unaffected if Loki is down.
- See `examples/monitoring/` for a ready Prometheus + Loki + Grafana stack.

### Metrics & observability

- `GET /metrics` returns Prometheus text exposition (no third-party client required) with about 40 metric families covering:
  - process (`stratos_info`, `stratos_up`, `stratos_uptime_seconds`), node CPU/memory/disk/uptime/processes and Windows running services;
  - subsystems, quota usage and per-subsystem instance/vCPU/memory/volume/service counts;
  - instances by node/status, services registered and reachable by target node;
  - health check state, failures, latency, auto-restart count, incidents;
  - jobs, job runs, backups, builds (`stratos_build_success`, `stratos_build_info`, last build time), deployments, alerts and indexed log counts.
- If `STRATOS_METRICS_TOKEN` is set, `/metrics` requires `Authorization: Bearer <token>` (or `?token=<token>`) and returns `401` otherwise.
- **Persisted history**: node telemetry is sampled every 6 s in memory and persisted to SQLite every 30 s (`metric_samples`), retained for 7 days. Node pages can switch **Telemetry** between **Live**, **1h**, **6h** and **24h**; history comes from `GET /api/metrics/history?node=linux|windows&minutes=5..10080` (downsampled to about 400 points).
- **Grafana**: point Prometheus at `http://127.0.0.1:8080/metrics`, or run the example stack in `examples/monitoring/` (Prometheus, Loki, Grafana with provisioned datasources).
- Example PromQL: `stratos_node_cpu_percent`, `stratos_health_check_healthy == 0`, `stratos_build_success == 0`, `stratos_services_reachable / stratos_services_total`.

### Remote access & SSO

The **Access & SSO** page shows the bind address and configures three independent layers. Stratos binds to `127.0.0.1:8080` by default.

**GitHub OAuth login**

1. Create a GitHub **Settings → Developer settings → OAuth Apps** application.
2. Homepage URL: your Stratos URL. Authorization callback URL: `https://<your-domain>/api/auth/oauth/github/callback` (or `http://127.0.0.1:8080/api/auth/oauth/github/callback` for local use; set `STRATOS_PUBLIC_URL` when Stratos runs behind a reverse proxy so the callback matches).
3. On **Access & SSO**, enter the client ID, client secret, comma-separated allowed GitHub usernames and enable **Sign in with GitHub**.
4. A **Continue with GitHub** button appears on the login page when OAuth is enabled (`GET /api/auth/providers` reports `{"github_oauth": true}`). The flow requests only `read:user`, uses a short-lived HttpOnly state cookie, reads the GitHub login and — if it is on the allowlist — creates an admin session. Failures redirect back to `/?oauth_error=invalid_state|not_allowed|exchange_failed|oauth_denied|disabled|missing_code` and are audited.
5. Every allowlisted GitHub account receives the single admin session; the allowlist is an authentication gate, not multi-user RBAC. Password login for `admin` remains available as a fallback.

**Tailscale Serve**

- With the Tailscale CLI installed and connected, **Enable Tailscale Serve** adds `https://<this-host>.<tailnet>.ts.net:8443` → `http://127.0.0.1:8080` using `tailscale serve --bg --yes --https=8443 …`. It does not enable Funnel and does not modify existing Serve/Funnel mappings (for example another app on 443). If port 8443/path `/` is already mapped to something else, it refuses instead of overwriting.
- **Disable** removes only that 8443 mapping (`tailscale serve --https=8443 off`); other mappings stay untouched.
- The page lists the current Tailscale Serve mappings and marks Funnel mappings as public to the internet.

**Caddy reverse proxy**

- Enter a public domain (for example `stratos.example.com`); Stratos writes `data/Caddyfile` with a reverse proxy to `127.0.0.1:8080`, forwarded proto/host headers and security headers, and — if `caddy` is installed — validates it with `caddy validate`. Stratos does not start or reload Caddy.
- Run it yourself: `caddy run --config data/Caddyfile`. Use `STRATOS_PUBLIC_URL=https://stratos.example.com` so the OAuth callback URL uses the public domain.

### Linux node

Tabs: **Overview**, **Services**, **Network & firewall**, **Automation**, **Maintenance**.

- Telemetry with **Live / 1h / 6h / 24h** charts, disks, IPs, top processes, kill process (root fallback via helper).
- Systemd unit control (start / stop / restart) as root through the helper.
- Listening TCP sockets with process/PID/exposure; UFW status/meta/rules (iptables fallback).
- Systemd timers and cron entries (`/etc/crontab`, `/etc/cron.d`, user crontabs).
- Upgradable apt packages (security flags, reboot-required badge), top-level disk usage analyzer, users/groups/SSH-key overview.
- **Terminal**: real PTY bash. Toggle **Root shell** (with confirmation) to run an unrestricted root bash on the host by entering PID 1's namespaces from a short-lived privileged Alpine container. Root mode resets when leaving the page.
- **Files**: browse/edit/upload/download/delete with optional root mode. Top-level system directories, the service user's home directory and the project folder are protected from one-click deletion.

### Windows node

Tabs: **Overview**, **Services**, **Network & firewall**, **Automation**, **Maintenance**.

- Telemetry with persisted history ranges via CIM/PowerShell, top processes, kill process (system-critical processes protected).
- Windows services: filter, start, stop, restart with confirmations.
- Listening TCP sockets with process names; firewall profiles and inbound rule search with enable/disable toggles.
- Scheduled Tasks: search, Run, Enable/Disable.
- Event Viewer: System or Application log, errors only or errors + warnings.
- Startup programs (`Win32_StartupCommand`) and installed hotfixes (`Get-HotFix`).
- **Terminal**: line-mode PowerShell executed on the Windows host (`cd`, `clear`, `exit`, Ctrl+C).
- **Files**: browse/edit/upload/download/delete across drives with Administrator rights. Drive roots, `C:\Windows`, `C:\Program Files*`, `C:\ProgramData\Stratos`, `C:\Users` and the current user's profile are protected from one-click deletion.

### Files & command bar

- Shared file UI with breadcrumbs, folder creation, multi-file upload (5 MB per file), download (6 MB cap), inline text editor (Ctrl/⌘+S to save) and recursive delete confirmation.
- `Ctrl+K` / `⌘K` opens the command bar: jump to any page (including Builds, Logs and Access & SSO), open a terminal/root shell, launch an instance, create a subsystem, register a service, change password or sign out.

### CLI & MCP server

The `cli/` folder contains a zero-dependency Python client, a terminal CLI and a stdio MCP server. All three use the same session login:

| Variable | Default | Purpose |
|---|---|---|
| `STRATOS_URL` | `http://127.0.0.1:8080` | Stratos base URL |
| `STRATOS_USERNAME` | `admin` | Admin username |
| `STRATOS_PASSWORD` | unset | Admin password |
| `STRATOS_PASSWORD_FILE` | `data/admin-password.txt` next to the CLI | File containing the password when `STRATOS_PASSWORD` is unset |

**CLI** (`cli/stratos`, or `python3 cli/stratos_cli.py`):

```bash
cli/stratos status                              # nodes, counts and node metrics
cli/stratos instances [--subsystem NAME]        # list instances
cli/stratos services                            # gateway services and reachability
cli/stratos launch sandbox web --template nginx --publish
cli/stratos logs web                            # live logs for an instance
cli/stratos logs --search error --node linux --minutes 120
cli/stratos blueprints
cli/stratos deploy cross-os-starter --name my-stack
cli/stratos builds
cli/stratos build my-api --watch --logs         # trigger + wait + print logs
cli/stratos jobs
cli/stratos run-job nightly-backup
cli/stratos metrics | head
cli/stratos access                              # OAuth / Tailscale / Caddy / metrics status
cli/stratos get /overview                       # raw API: get|post|patch|delete PATH [JSON]
```

`--json` is supported on the main listing commands for scripting.

**MCP server** (`cli/mcp_server.py`, stdio JSON-RPC — stdout is reserved for protocol messages):

```json
{
  "mcpServers": {
    "stratos": {
      "command": "python3",
      "args": ["/path/to/stratos-control-plane/cli/mcp_server.py"],
      "env": {
        "STRATOS_URL": "http://127.0.0.1:8080",
        "STRATOS_USERNAME": "admin",
        "STRATOS_PASSWORD_FILE": "/path/to/stratos-control-plane/data/admin-password.txt"
      }
    }
  }
}
```

- Protocol versions `2025-06-18`, `2025-03-26` and `2024-11-05` are accepted (falls back to `2024-11-05`).
- **24 tools**: `stratos_overview`, `list_subsystems`, `list_instances`, `list_services`, `test_service`, `get_instance_logs`, `search_logs`, `launch_instance`, `list_blueprints`, `deploy_blueprint`, `list_deployments`, `rollback_deployment`, `health_summary`, `run_health_check`, `list_jobs`, `run_job`, `list_backups`, `backup_volume`, `list_builds`, `start_build`, `get_metrics`, `access_status`, `list_volumes`, `auth_providers`.
- Mutating tools run with the same admin privileges as the UI; `rollback_deployment` is destructive (tears down and recreates the subsystem). `start_build` accepts `wait: true` (up to 600 s) to block until the build finishes.
- The CLI and MCP server use the admin password just like the UI; protect `data/admin-password.txt` and pass credentials through the MCP client's environment.

## API overview

All `/api/*` routes except `/api/health`, `/api/auth/providers`, `/api/auth/login`, `/api/auth/oauth/github/*` and `/api/hooks/github/{build_id}` require the session cookie. `/gw/*` and the terminal WebSocket accept session auth; the gateway also accepts `X-API-Key` / Bearer subsystem keys. `/metrics` is unauthenticated unless `STRATOS_METRICS_TOKEN` is set. Errors return `{"detail": "..."}`.

| Area | Endpoints |
|---|---|
| Auth | `POST /api/auth/login`, `/logout`, `/change-password`; `GET /api/auth/me`, `/api/auth/providers`; `GET /api/auth/oauth/github/start`, `/callback` |
| Access | `GET /api/access/status`, `/api/access/caddyfile`; `GET/PATCH /api/access/settings`; `POST/DELETE /api/access/tailscale/serve` |
| Overview | `GET /api/health`, `/api/overview`, `/api/topology` |
| Nodes | `GET /api/nodes`, `/api/nodes/{linux\|windows}`, `.../processes`, `POST .../processes/{pid}/kill` |
| Linux toolkit | `GET/POST /api/nodes/linux/systemd`, `.../systemd/action`, `/ports`, `/firewall`, `/automation`, `/updates`, `/users`, `/disk?path=` |
| Windows toolkit | `GET/POST /api/nodes/windows/services`, `.../services/action`, `/ports`, `/tasks`, `/tasks/action`, `/events`, `/firewall`, `/firewall/action`, `/startup`, `/updates` |
| Subsystems | `GET/POST /api/subsystems`; `GET/PATCH/DELETE /api/subsystems/{id}`; `POST .../rotate-key` |
| Blueprints | `GET/POST /api/blueprints`; `GET/DELETE /api/blueprints/{id}`; `POST .../deploy`; `POST /api/blueprints/from-subsystem/{sid}` |
| Deployments | `GET /api/deployments`; `GET /api/deployments/{id}`; `POST /api/deployments/{id}/rollback` |
| Builds | `GET/POST /api/builds`; `GET/PATCH/DELETE /api/builds/{id}`; `POST /api/builds/{id}/build`, `/rotate-webhook`; `POST /api/hooks/github/{build_id}` (HMAC or token) |
| Logs | `GET /api/logs/search?q=&node=&source=&minutes=&limit=`; `GET /api/logs/sources` |
| Metrics | `GET /metrics` (Prometheus text; optional bearer token); `GET /api/metrics/history?node=&minutes=` |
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

Trigger a build from CI with the build's webhook token:

```bash
curl -fsS -X POST "https://stratos.example.com/api/hooks/github/<build-id>" \
  -H "X-Stratos-Token: <build-webhook-secret>" \
  -H "Content-Type: application/json" \
  -d '{"ref":"refs/heads/main"}'
```

## Project layout

```
stratos-control-plane/
├── app/
│   ├── main.py            FastAPI app, routes, exception handlers, lifecycle
│   ├── cloud.py           subsystems, volumes, instances, services, probes, secret injection
│   ├── blueprints.py      built-in/custom blueprints, deploy, rollback, {{build:…}} resolution
│   ├── builds.py          Git clone → docker build → versioned tags, webhooks, auto-deploy
│   ├── access.py          GitHub OAuth login, Tailscale Serve, Caddyfile generation
│   ├── secrets_store.py   encrypted write-only secrets
│   ├── crypto.py          Fernet vault key + encrypt/decrypt helpers
│   ├── health.py          health checks, incidents, self-healing worker
│   ├── alerts.py          alert channels, dispatch, delivery log
│   ├── scheduler.py       cron parser/worker, jobs, backups, restore, offsite (restic/rclone)
│   ├── logs_store.py      log shipper/indexer, search, 7-day retention, optional Loki push
│   ├── metrics_exporter.py Prometheus text exposition for /metrics
│   ├── metrics_hub.py     telemetry sampler, in-memory ring buffer, SQLite history
│   ├── node_extras.py     ports, firewall, timers/cron, tasks, events, updates, users, disk
│   ├── gateway.py         /gw reverse proxy
│   ├── terminal.py        Linux PTY + Windows line-mode WebSocket sessions
│   ├── files_api.py       Linux/Windows/root file operations
│   ├── linux_node.py      telemetry, processes, systemd
│   ├── windows_node.py    PowerShell adapter, services, supervised processes
│   ├── root_helper.py     privileged Docker + nsenter helper
│   ├── auth.py, db.py, audit.py, config.py
├── cli/
│   ├── stratos            launcher for the CLI
│   ├── stratos_cli.py     argparse CLI
│   ├── stratos_client.py  stdlib HTTP client with session login
│   └── mcp_server.py      stdio MCP server (JSON-RPC)
├── web/
│   ├── index.html
│   └── assets/            core.js, views.js, app.css, icons.svg, favicon.svg, fonts/, vendor/
├── scripts/               stratos.service (systemd template), reset_password.py
├── examples/
│   ├── github-actions/stratos-deploy.yml
│   └── monitoring/        Prometheus + Loki + Grafana Compose stack
├── .github/workflows/ci.yml
├── requirements.txt
├── run.sh
├── LICENSE                MIT
├── THIRD_PARTY_NOTICES.md
└── README.md
```

`data/` is created at runtime and is ignored by git. It holds `stratos.db`, `admin-password.txt`, `secrets.key`, `server.pid`, logs, `backups/`, temporary `builds/` clones and the generated `Caddyfile`.

## Security model

Stratos is a **single-operator, full-control tool**: one admin account deliberately exposes powerful capabilities. Protect access accordingly.

- Admin password is stored in `data/admin-password.txt` (`0600`) and hashed with PBKDF2-SHA256 in SQLite. Sessions are random 256-bit tokens stored hashed, delivered as HttpOnly `SameSite=Lax` cookies. Login attempts are rate-limited per IP.
- **GitHub OAuth** is an alternative login for the same admin account. Only GitHub usernames on the allowlist are accepted; the allowlist is not per-user authorization. OAuth client secret, allowlist and public domain are encrypted at rest with the vault key. Password login for the admin user remains available as a fallback; the flow uses a 10-minute HttpOnly state cookie and requests only the `read:user` scope.
- **Tailscale Serve** is enabled per host as tailnet-only HTTPS on port 8443 and never enables Funnel. The service still listens on loopback; existing Serve/Funnel mappings are never rewritten.
- **Caddy** is optional and never started by Stratos; if you run it for a public domain, it exposes the admin UI to the internet, so use GitHub OAuth and/or a strong password.
- **Metrics**: `/metrics` is unauthenticated by default on loopback. If Stratos is reachable beyond loopback, set `STRATOS_METRICS_TOKEN`. The metrics endpoint exposes resource names, counts and statuses — not secrets or environment values.
- **Builds**: webhook secrets are random 32-character values stored encrypted (Fernet) and verified with constant-time comparison (HMAC-SHA256 for GitHub, header token for CI). Builds execute `git clone` with the host's credentials and `docker build` with the Docker daemon's privileges; only configure repositories you trust. The token/HMAC authenticates the trigger, not the repository contents.
- **Offsite backups** decrypt only the secrets selected on the job and pass them as environment variables to `restic`/`rclone`; job output is stored in `job_runs` and can include repository/bucket paths, so treat job runs as sensitive.
- Subsystem API keys are stored only as SHA-256 hashes, shown once and scoped to one subsystem. The gateway strips session cookies, API-key headers and `Authorization` before proxying.
- Inputs to Docker and PowerShell are validated, quoted or passed base64-encoded — never interpolated into a shell string.
- Secrets, alert credentials, OAuth settings and webhook secrets are encrypted at rest with `data/secrets.key` (`0600`). Back up that key with the database. A secret injected into a container/process is visible in that runtime's environment to anyone who can inspect processes on the host, as with any env var.
- **CLI & MCP server** log in with the admin password and therefore have full operator privileges. The MCP stdio server is meant to be launched by your MCP client; do not expose it over a network.
- **Linux root access**: the backend runs as an unprivileged user, but that user is in the `docker` group — already root-equivalent on the host. Explicit root operations (root terminal, root file mode, systemd actions, process-kill fallback, root backup jobs) use a short-lived privileged container that enters the host namespaces.
- **Windows Administrator**: Windows actions run as the Windows account visible to WSL. Anyone with Stratos access can control Windows services, tasks, firewall rules and files.
- **Transport**: the default bind is `127.0.0.1` over plain HTTP. If you bind elsewhere, put Stratos behind TLS (Caddy or Tailscale Serve) and a strong password.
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
- **Builds**: run only on the Linux host (`git` and `docker` required). One clone/build per build configuration at a time; clone timeout 240 s, Docker build timeout 900 s, log tail ~9 KB. Image tags are `stratos/<name>:vN`; each build increments N, and `:latest` follows the newest successful image. Auto-deploy creates `<prefix>-vN` as a brand-new subsystem and leaves old versions running — delete retired subsystems manually. If a deploy fails, the built image and build succeed; the deploy error is shown on the build and in Activity. Deleting a build or blueprint does not remove Docker images or deployed subsystems. Private repositories rely on host git credentials; there is no GitHub App integration or in-app credential store.
- **Logs**: indexed logs are retained 7 days and search is substring matching (not full-text ranked). The shipper captures the latest 300 Docker log lines per container per poll and polls Windows logs every ~20 s, so very high-volume workloads can miss lines between polls. Loki pushing is best-effort.
- **Metrics**: persisted history samples node CPU/memory/disk/processes every 30 s, retained 7 days and downsampled to about 400 points; `/metrics` is rendered on each scrape from live state and SQLite. Build/health/job metrics reflect the current state at scrape time.
- **OAuth**: requires a real GitHub OAuth App (client ID/secret) and a callback URL reachable by GitHub; `STRATOS_PUBLIC_URL` should match the external URL when behind Caddy. `STRATOS_GITHUB_OAUTH_BASE` / `STRATOS_GITHUB_API_BASE` exist for mock testing and GitHub Enterprise-style endpoints. GitHub OAuth does not create separate Stratos users or roles.
- **Tailscale**: requires the `tailscale` CLI, a connected tailnet and permission to run `tailscale serve`. Stratos reserves HTTPS port 8443 for itself and refuses if that port/path is used by another proxy. Disabling removes only the 8443 mapping.
- **Caddyfile**: generated into `data/Caddyfile`; when no public domain is saved the placeholder `stratos.example.com` is used. Stratos validates with the local `caddy` binary if present but never starts or reloads Caddy itself.
- **Offsite backups**: run on the Linux host with `restic` or `rclone` installed; commands time out after 600 s. Paths must exist and be absolute (up to 20); the default is `data/backups`. Windows volume zips remain on Windows. restic auto-initialises a missing repository; rclone uses `copy` (never deletes destination files). Secret values are passed through the environment, not stored on the job.
- **CLI/MCP**: authenticate with the admin username/password session; OAuth and API-key auth are not used. The MCP server is stdio-only (no HTTP/SSE transport).
- Toolkit tabs: Linux firewall and timers/cron are read-only views (edit rules in the root terminal); Windows firewall and Task Scheduler actions are live controls. Disk usage scans are capped at 25 s and cached briefly.
- Windows `Get-WinEvent` and `Get-HotFix` availability depends on the installed PowerShell/.NET version.

## Third-party components

Bundled frontend assets (xterm.js, xterm addon-fit, Lucide icons, Inter, JetBrains Mono) are distributed under their respective open-source licenses — see `THIRD_PARTY_NOTICES.md`. Python dependencies are installed from `requirements.txt` under their own licenses. The optional example stack (`examples/monitoring/`) references Prometheus, Loki and Grafana container images under their own licenses.

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 cwman402.

![Stratos Control Plane](Stratos.jpg)
