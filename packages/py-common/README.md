# tradeus-common

Code shared by the TradeUS Python services. It is the Python counterpart of the
`@tradeus/*` npm packages next to it.

## What is in it

| Module | Used by | Purpose |
| --- | --- | --- |
| `tradeus_common.rabbitmq` | email, prediction, sentiment, symbol-alert | One robust aio-pika connection and one channel per process, plus exchange/queue helpers and a health probe. Logs the broker URL with the password hidden. |

Before this package, each of those four services kept its own copy of the
connection class (71 to 166 lines each), and the copies had drifted: different
health payloads, a different API in prediction-service, and all four logged
`RABBITMQ_URL` with the password in it.

Health endpoints are not shared on purpose: each service checks different
dependencies (MongoDB, Redis, Qdrant, the model), so a common version would
only be a wrapper around service-specific code.

## Usage

Each service points the shared class at its broker once, in its own
`app/rabbitmq/connection.py`:

```python
from tradeus_common.rabbitmq import RabbitMQConnection
from app.config import settings

RabbitMQConnection.configure(settings.rabbitmq_url, connection_name=settings.service_name)
```

The rest of the service imports `RabbitMQConnection` from that module and calls
`get_channel()`, `declare_exchange()`, `declare_queue()`, `health_check()`,
`is_connected()` and `close()`.

## Installing

**Docker.** The package is outside each service's build context, so
`docker-compose.dev.yml` passes it as the named build context `py-common`, and
the service Dockerfiles `pip install` it from there. To build an image by hand:

```bash
docker build --build-context py-common=packages/py-common services/email-service
```

**Local development.** Install the package into the service's virtualenv in
editable mode:

```bash
pip install -e packages/py-common
```

## Tests

```bash
cd packages/py-common
pip install -e ".[test]"
pytest
```
