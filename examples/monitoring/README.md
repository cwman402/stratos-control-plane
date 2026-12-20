# Monitoring example — Prometheus, Loki and Grafana

An optional local observability stack for Stratos:

- **Prometheus** scrapes Stratos at `http://127.0.0.1:8080/metrics` (the bundled `prometheus.yml`).
- **Loki** receives mirrored logs from Stratos when `STRATOS_LOKI_URL` is set.
- **Grafana** starts with Prometheus and Loki provisioned as datasources.

Everything binds to loopback and uses Docker host networking so the containers can reach Stratos on its default `127.0.0.1:8080`.

## Start

From the repository root:

```bash
docker compose -f examples/monitoring/docker-compose.yml up -d
```

| Service | URL |
|---|---|
| Prometheus | http://127.0.0.1:9090 |
| Loki | http://127.0.0.1:3100 |
| Grafana | http://127.0.0.1:3000 (`admin` / `change-me` — change it) |

## Forward Stratos logs to Loki

Restart Stratos with `STRATOS_LOKI_URL` pointing at Loki:

```bash
STRATOS_LOKI_URL=http://127.0.0.1:3100 ./run.sh
```

The log shipper indexes workload and build logs locally (retained 7 days) and also pushes new lines to `<STRATOS_LOKI_URL>/loki/api/v1/push` with the labels `job="stratos"`, `node`, `source`, `stream` and, for workloads, `instance` and `subsystem`.

## Protect /metrics with a token

By default `/metrics` is unauthenticated so a local Prometheus can scrape it. To require a token:

```bash
STRATOS_METRICS_TOKEN='generate-a-long-random-token' ./run.sh
```

Then uncomment the `authorization` block in `examples/monitoring/prometheus.yml`, set the same token as `credentials`, and restart Prometheus (`docker compose -f examples/monitoring/docker-compose.yml restart prometheus`). Scrapers may send `Authorization: Bearer <token>`; `?token=<token>` is also accepted.

## Useful queries

PromQL (Prometheus):

```promql
stratos_node_cpu_percent
stratos_node_memory_percent
stratos_health_check_healthy == 0
stratos_build_success == 0
stratos_services_reachable / stratos_services_total
stratos_backups_total
```

LogQL (Loki):

```logql
{job="stratos"} |= "error"
{job="stratos", node="windows"}
{job="stratos", instance="web"}
```

## Notes

- The bundled metrics endpoint exposes node telemetry, subsystem quotas and usage, instance and service counts, health check state, incidents, job runs, backups, builds, deployments, alert deliveries and log counts (about 40 metric families).
- Stratos persists metric samples every 30 seconds and keeps 7 days for the **Telemetry** 1h / 6h / 24h ranges in the UI (`GET /api/metrics/history`). Prometheus keeps 15 days in this example.
- If Stratos runs on another host/port, edit the target in `examples/monitoring/prometheus.yml`.
- To stop the stack: `docker compose -f examples/monitoring/docker-compose.yml down` (add `-v` to also delete its data volumes).
