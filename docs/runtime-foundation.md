# Runtime foundation

This repository keeps the Lesson 11 IoT application as its baseline. The README identifies the source commit and baseline behavior; `SCENARIO.md` describes the MacroController work added for S06. Do not describe baseline capabilities as new S06 behavior or claim test results that were not observed.

## Services and interfaces

| Compose service | Responsibility | Runtime interface |
| --- | --- | --- |
| `gateway` | Bridges the device-side MQTT broker to the application broker and registration API. | Private MQTT on `gateway:1883`; backend at `http://backend:8000`. |
| `environment` | Supplies simulated device readings and receives simulated effects. | HTTP on `environment:8081`. |
| `sensors` | Reads simulated sensor values and publishes them to the Gateway. | MQTT at `gateway:1883`; environment at `http://environment:8081`. |
| `actuators` | Receives device commands and reports simulated effects. | MQTT at `gateway:1883`; backend at `http://backend:8000`; environment at `http://environment:8081`. |
| `public-broker` | Local application-side MQTT broker for the default stack. | MQTT on `public-broker:1883`; host port `11883` bound to loopback. |
| `ingestion` | Validates application telemetry and stores accepted readings. | MQTT at `public-broker:1883`; PostgreSQL via `DATABASE_URL`. |
| `postgres` | Stores raw and processed telemetry and registration data. | Internal PostgreSQL on `postgres:5432`; readiness uses `pg_isready`. |
| `backend` | Serves the HTTP API and control endpoints. | HTTP on `backend:8000`; host port `18000` bound to loopback. |
| `frontend` | Serves the dashboard and proxies `/api/` requests to the backend. | HTTP on `frontend:80`; host port `18080` bound to loopback. |

The API readiness path is `/api/v1/health`. The browser API proxy is configured in `frontend-web/nginx.conf`. MQTT topic roots are centralized in `configurations/constants.py`; broker hosts and ports are set in Compose. The external-broker overlay is in `compose.external.yaml` and retains the baseline topic namespace documented in the README.

## Shared configuration

`compose.yaml` is the runtime source of truth for service names, dependency ordering, health checks, internal endpoints and local ports. `group.yml` records the same Compose path, service names, broker probe, API and dashboard URLs, and the commands used by CI. Keep those values synchronized when changing a service or interface.

| Setting | Default | Where it is used |
| --- | --- | --- |
| `LESSON11_MQTT_PORT` | `11883` | Loopback host port for the local application broker. |
| `LESSON11_API_PORT` | `18000` | Loopback host port for the backend API. |
| `LESSON11_WEB_PORT` | `18080` | Loopback host port for the dashboard. |
| `DATABASE_URL` | Internal `postgres` service URL in Compose | Ingestion and backend database connection. |
| `PUBLIC_MQTT_HOST` / `PUBLIC_MQTT_PORT` | `public-broker` / `1883` | Gateway and backend application-broker connection. |
| `MQTT_HOST` / `MQTT_PORT` | `gateway` / `1883` for device services | Sensors and actuators connect to the private device broker. |

Compose health checks gate startup on PostgreSQL, the public broker, the backend, Gateway and simulated environment. The sensors, actuators, ingestion and frontend services declare their startup dependencies in `compose.yaml`. These checks confirm service readiness, not that a complete S06 acceptance case has passed.

## Start and check SQL

From the repository root:

```sh
docker compose up --build --wait
docker compose ps
docker compose exec postgres pg_isready -U telemetry -d telemetry
```

The command should report PostgreSQL as accepting connections. To inspect initialization without changing data, open a read-only SQL session:

```sh
docker compose exec postgres psql -U telemetry -d telemetry -c \
  "SELECT to_regclass('public.telemetry_events') AS telemetry_events;"
```

Stop the stack with `docker compose down`; this preserves the default SQL volume. Use the isolated project and `down --volumes` procedure in the README only when intentionally discarding that disposable test database.
