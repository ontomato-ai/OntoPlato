# Trigger Event Ingress

## Decisions

- A trigger has one source kind: `event`.
- `schedule` and `manual` keep their original source shapes and execution behavior.
- Event transport is an ingress binding, not a workflow execution concept.
- Supported ingress kinds in the first release:
  - `http`
  - `kafka`
  - `rabbitmq`
  - `activemq`
- MQ adapters are user-side source adapters, analogous to PostgreSQL, DuckDB, Neo4j and Elasticsearch adapters.
- The product provides protocol clients and adapter implementations. It does not install, host or own the MQ broker.
- `Event Source Adapter` is an internal provider interface, not a user-facing product concept.
- MQ connection configuration belongs to the trigger source. Users configure it directly on the trigger under the
  discriminated `ingress` object.
- All ingress kinds accept the same CloudEvents 1.0 JSON envelope.
- Sensitive ingress fields are encrypted separately at persistence time and omitted from trigger run snapshots.
- `orderingKey` points into the CloudEvents `data` object.
- `maxConcurrency` limits active runs of one trigger.
- A configured `orderingKey` serializes runs with the same value and allows independent values to run in parallel up to
  `maxConcurrency`.

`schedule` and `manual` do not use the CloudEvents envelope. They retain the existing clock and click invocation paths.
Legacy event source kinds (`httpService`, `domainEvent`, `agentSignal` and logical `queue`) are not interpreted at
runtime; event triggers must use the canonical `event` source with an explicit `ingress` binding.

## Canonical Event

```json
{
  "specversion": "1.0",
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "source": "hr-system",
  "type": "employee.review.requested",
  "subject": "employee/staff01",
  "time": "2026-12-03T06:00:00Z",
  "datacontenttype": "application/json",
  "data": {
    "employeeId": "staff01",
    "requestId": "HR-2026-001"
  }
}
```

Rules:

- `id` is the idempotency key. HTTP may also send `Idempotency-Key`; when present it must equal `id`.
- `source` identifies the producer system.
- `type` is the business event type used by trigger filters.
- `data` is the business payload. It must be an object or absent.
- Kafka value, RabbitMQ body and ActiveMQ text message body all contain this JSON object.

## HTTP Delivery

Send HTTP ingress events to:

```text
POST /api/data-query/platform/triggers/{triggerId}/events
tk: <platform token>
Content-Type: application/json
```

The body is the canonical CloudEvent above. `Idempotency-Key` is optional because `id` is already the idempotency key;
when the header is present it must equal the CloudEvent `id`. A successful request returns the admitted Trigger Run.
Authentication and Trigger permissions are the platform's existing data-query rules.

An HTTP ingress with `"access": "public"` admits events without a credential. It runs them as the Trigger executor,
answers only `{"id": "<run id = CloudEvent id>", "status": "<run status>"}`, admits at most `maxPerMinute` new events
per minute (`429 RATE_LIMITED` beyond that; replays of an admitted `id` do not count) and rejects larger HTTP bodies
before JSON parsing (`413 EVENT_TOO_LARGE`). The optional `ingress.maxEventKiB` applies only to public HTTP ingress.
It accepts integer values from 1 to 65536 and defaults to 64 KiB. Count the whole UTF-8 envelope, including encoded files. Publishing such a Trigger requires the `trigger.lifecycle.change` management operation.

## Trigger Source

HTTP (`access` defaults to `member`; `maxPerMinute` is required for, and only for, `"access": "public"`):

```json
{
  "kind": "event",
  "ingress": {
    "kind": "http",
    "eventTypes": ["employee.review.requested"]
  },
  "orderingKey": "/employeeId",
  "maxConcurrency": 2
}
```

Kafka:

```json
{
  "kind": "event",
  "ingress": {
    "kind": "kafka",
    "bootstrapServers": "kafka.internal:9092",
    "securityProtocol": "SASL_SSL",
    "saslMechanism": "PLAIN",
    "username": "ontomato",
    "password": "<secret>",
    "topic": "hr.events",
    "consumerGroup": "ontomato-employee-review",
    "eventTypes": ["employee.review.requested"]
  },
  "orderingKey": "/employeeId",
  "maxConcurrency": 4
}
```

RabbitMQ:

```json
{
  "kind": "event",
  "ingress": {
    "kind": "rabbitmq",
    "host": "rabbit.internal",
    "port": 5672,
    "vhost": "/",
    "username": "ontomato",
    "password": "<secret>",
    "queue": "employee-review",
    "declareQueue": true,
    "eventTypes": ["employee.review.requested"]
  },
  "maxConcurrency": 2
}
```

ActiveMQ:

```json
{
  "kind": "event",
  "ingress": {
    "kind": "activemq",
    "brokerUrl": "tcp://activemq.internal:61616",
    "username": "ontomato",
    "password": "<secret>",
    "queue": "employee-review",
    "eventTypes": ["employee.review.requested"]
  },
  "maxConcurrency": 2
}
```

## Ingress Providers

`EventIngressProvider` is an internal SPI, analogous to `DataAdapterProvider` but with subscription, receive,
acknowledge and reconnect capabilities. It is not a maintenance page resource and users do not create or select it.

The user sees only the trigger's discriminated ingress configuration:

- `kafka`: bootstrap servers, security fields, topic, consumer group.
- `rabbitmq`: host/port/vhost or URI, credentials, queue.
- `activemq`: broker URL, credentials, queue.

Persistence rules:

- Non-secret ingress fields stay in the trigger definition.
- Secret fields are encrypted in a companion trigger-secret record.
- Trigger reads return secret names and configured status, never raw values.
- Trigger run snapshots store a sanitized source definition without secrets.
- Updating an existing trigger with an omitted or masked secret preserves the stored secret.

Only `http` uses the platform event endpoint. `kafka`, `rabbitmq` and `activemq` subscribe directly to user-side
brokers. The product does not install, provision or own those brokers.

## Delivery Semantics

- HTTP ingress derives idempotency from the CloudEvents `id`.
- MQ ingress commits/acknowledges only after the event is durably admitted to `trigger_run`.
- A transient admission failure leaves the message unacknowledged for broker redelivery.
- A malformed CloudEvent is acknowledged and recorded as an ingress rejection in logs, preventing an endless poison
  message loop.
- Kafka consumer groups provide transport-level partitioning; the trigger still applies its own `orderingKey` and
  `maxConcurrency`, so behavior is identical across brokers.
- RabbitMQ and ActiveMQ use manual acknowledgement.

## Legacy Event Sources

The runtime protocol only accepts canonical `event` sources with an explicit `ingress` binding (`http`, `kafka`,
`rabbitmq`, `activemq`, or `platform`). Historical offline Praxis trigger migration scripts have been removed;
scheduled trigger upgrades from 4.1 to 5.0 are handled by the platform upgrade path, and event triggers must be
configured directly with a canonical `event` source and real broker binding.

## Local Verification

Start the test-only brokers:

```bash
docker compose -p ontomato-mq-test -f dev/mq.compose.yml up -d
```

The Compose file exposes Kafka on `127.0.0.1:19092`, RabbitMQ AMQP/management on `5672` / `15672`, and ActiveMQ
OpenWire/web console on `61616` / `8161`. These containers are test dependencies, not product deployment components.

Run the four-ingress end-to-end test:

```bash
pnpm --filter @ontomato/praxis e2e:local-mq-ingress
```

The local E2E helper requires `E2E_PRINCIPAL_CREDENTIALS` as standard JSON. It verifies admission, Trigger Run
completion, workflow completion and the trigger label for HTTP, Kafka, RabbitMQ and ActiveMQ.

Run the read-only maintenance-page test:

```bash
pnpm --filter @ontomato/praxis e2e:local-trigger-ui
```

## Verification

Verified locally on 2026-12-03:

- Java event contract, controller, execution, secret, supervisor and panel tests: 33 passed.
- Platform schedule panel tests: 11 passed.
- Praxis non-integration tests: 118 passed, including scheduled/manual/event trigger coexistence.
- Praxis, Workbench and platform-schedule type checks passed.
- Real local E2E passed for HTTP, Kafka, RabbitMQ and ActiveMQ; every Trigger Run and workflow reached `completed`.
- Existing Trigger E2E passed for scheduled auto-first, scheduled human-first, manual invocation, queue ordering,
  concurrent HTTP events, domain events and Agent signals.
- Trigger maintenance E2E confirmed read-only definitions, source/activation/parameter details, and enable/disable
  round trip.

Compatibility:

- `schedule` Trigger creation, manual invocation and scheduled execution remain on the original path.
- `manual` runs retain their original trigger label and behavior.
- The runtime protocol accepts canonical `event` sources only; legacy event source kinds are rejected.

## Known Gaps

- Kafka `SSL` / `SASL_SSL` protocol selection and SASL credentials are supported, but custom truststore/key-store
  material is not exposed yet.
- RabbitMQ and ActiveMQ TLS certificate material is not exposed yet.
- MQ clients reconnect and redeliver failed admissions, but broker connection metrics and health history are not
  persisted as product-visible state.
- Maintenance pages intentionally do not create, edit or delete Triggers. Those operations belong to the
  `process_admin` skill path.

## Progress

- [x] Unified event contract and CloudEvents validation
- [x] Inline ingress configuration with secret separation and encrypted persistence
- [x] HTTP ingress on the unified envelope
- [x] Kafka adapter
- [x] RabbitMQ adapter
- [x] ActiveMQ adapter
- [x] Trigger ingress supervisor and lifecycle
- [x] Unit tests
- [x] Local broker integration tests
