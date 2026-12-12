# Controller entry and group dispatch (PR 09)

The controller is the only public S06 command path. The browser or caller supplies a command and an open tick ID; the backend resolves the demo identity and checks its server-side group allowlist before it records or publishes anything. Client-supplied `actor_id`, role and permission fields are rejected.

## Run configuration

Set a fresh `S06_RUN_ID` for the same run in the API, simulator and state-report subscriber. Compose defaults the broker to `test.mosquitto.org:1883`; `S06_MQTT_HOST` and `S06_MQTT_PORT` can point to a local test broker. The controller uses the distinct client ID `s06-{run_id}-controller` and publishes UTF-8 JSON at QoS 1.

`S06_CONTROL_GROUP_ACTORS` is a semicolon-separated server configuration of group IDs and seeded actor UUIDs, for example:

```text
GROUP-01=13000000-0000-4000-8000-000000000001
```

The Compose default authorizes the fictional A1 demo actor for GROUP-01. A2 and A3 are not on the allowlist and receive 403. These fixed teaching credentials are public fixture values, not production authentication. An empty setting denies all control. The API returns 503 for command submission if no `S06_RUN_ID` is configured.

Apply the S06 storage migrations explicitly before using command history:

```sh
docker compose exec backend python -m ingestion.s06_schema
docker compose exec backend python -m ingestion.s06_state_schema
```

Start the device process and PR 08 state subscriber with the same run ID so commands produce independently received reports:

```sh
python -m s06_simulator.device
python -m ingestion.s06_state_main
```

The device and state subscriber can also run in the backend container with `docker compose exec backend ...`. Keep the two processes on their own MQTT client roles.

The controller starts its existing asynchronous MQTT connection without waiting for a broker handshake. Broker downtime does not prevent API startup or baseline endpoint access: dispatch is `unconfirmed` until the connection is ready. The connection retries in the background and can recover without restarting the API. A synchronous broker-start failure is logged without private details, and transport cleanup still runs on shutdown or failed startup. Invalid configuration remains a startup error.

## API

Send the `Authorization: Bearer <demo-credential>` header. A valid actor must also be allowlisted for the target group.

| Method and path | Result |
| --- | --- |
| `POST /api/v1/s06/control/devices/{device_id}/commands` | Authorized single-device command; used for S06-C22. |
| `POST /api/v1/s06/control/groups/{group_id}/commands` | Authorized command for every registered group member; used for S06-C06. |
| `GET /api/v1/s06/control/devices/{device_id}/commands/{command_event_id}` | Command and actual report for one device. |
| `GET /api/v1/s06/control/groups/{group_id}/commands/{command_event_id}` | Per-device report aggregation for the command ID. |

The POST body contains exactly a supported `command` (such as `cool` or `turn lights off`) and `tick_id`. PR 10 routes manual commands through [tick collection and finalization](controller-10.md). Open the tick through the group ticks endpoint first, queue all readings and manual candidates, then finalize it as the same authenticated actor. The command routes return 202 while collecting and do not publish; requests without an open tick return 409. Finalization generates candidate command IDs, records every candidate before publishing any selected command, and returns each selected candidate's MQTT acknowledgement status. It does not claim the device applied the command. Poll the GET endpoint with the candidate ID for actual state reports. Until a device report arrives, its report status remains `awaiting_report` and no state/effect is fabricated. The GET response separates `report_status`, reported state, effect and the full actuator snapshot for each site.

Unauthenticated requests return 401; authenticated actors outside the group allowlist return 403. Neither path writes command history or publishes MQTT. Missing SQL or MQTT, and unconfirmed MQTT publication, are reported without exposing credentials or internal errors. A publish without PUBACK is shown as `unconfirmed`, because the broker may have received it despite the missing acknowledgement.

This PR implements manual authorization and dispatch. Environmental rules and same-tick arbitration are added in PR 10.
