# RabbitMQ topology

Every service-to-service event in TradeUS goes through one of four topic
exchanges. This table is the single place that lists who publishes what and who
listens. Update it in the same change whenever an exchange, routing key or
queue changes.

```mermaid
flowchart LR
    CP[collector-price] -- "price.{symbol}" --> PX((tradex.prices))
    PX -- "price.#" --> WS[ws-gateway x N]
    PX -- "price.#" --> PS[prediction-service]

    SS[sentiment-service] -- "sentiment.result / alert / batch" --> SX((sentiment.exchange))
    SX -- "sentiment.result.# / alert.# / batch.#" --> WS
    SX -- "sentiment.alert.#" --> SA[symbol-alert-service]

    SA -- "email.send.alert" --> EX((email.exchange))
    EX -- "email.send.#" --> ES[email-service]

    SA -- "alert.notification.{symbol}" --> AX((alert.exchange))
    ES -- "alert.email.status" --> AX
    AX -- "alert.notification.# / alert.email.#" --> WS

    PS -- "prediction.{symbol}.{interval}" --> RX((prediction.exchange))
```

## Exchanges

All four are `topic` exchanges declared `durable` by every service that touches
them, so start order does not matter.

| Exchange | Publisher | Routing keys | Consumers |
| --- | --- | --- | --- |
| `tradex.prices` | collector-price | `price.{symbol}` (lower case) | ws-gateway, prediction-service |
| `sentiment.exchange` | sentiment-service | `sentiment.result.{SYMBOL}`, `sentiment.alert.{SYMBOL}.{type}`, `sentiment.batch.complete` | ws-gateway, symbol-alert-service (alerts only) |
| `email.exchange` | symbol-alert-service | `email.send.alert` | email-service |
| `alert.exchange` | symbol-alert-service, email-service | `alert.notification.{symbol}`, `alert.email.status` | ws-gateway |
| `prediction.exchange` | prediction-service | `prediction.{symbol}.{interval}` | none yet (see below) |

## Queues

| Queue | Owner | Binding | Properties | Why |
| --- | --- | --- | --- | --- |
| `ws-gateway.{INSTANCE_ID}` | ws-gateway | `tradex.prices` / `price.#` | non-durable, auto-delete, no-ack | One queue per replica so every replica gets every tick. A missed tick is replaced by the next one, so there is no point persisting it. |
| `ws-gateway.sentiment.{INSTANCE_ID}` | ws-gateway | `sentiment.exchange` / `sentiment.result.#`, `sentiment.alert.#`, `sentiment.batch.#` | non-durable, auto-delete, no-ack | Same fan-out to every replica. |
| `ws-gateway.alert.{INSTANCE_ID}` | ws-gateway | `alert.exchange` / `alert.notification.#`, `alert.email.#` | non-durable, auto-delete, no-ack | Same fan-out to every replica. |
| `prediction.price.queue` | prediction-service | `tradex.prices` / `price.#` | durable, `x-message-ttl` 60 s | The service keeps only closed candles and reloads missed ones from Binance, so old messages have no value. |
| `symbol-alert.sentiment.queue` | symbol-alert-service | `sentiment.exchange` / `sentiment.alert.#` | durable, ack after processing | An alert must not be lost while the service restarts. |
| `email.send.queue` | email-service | `email.exchange` / `email.send.#` | durable, ack after processing | Same for outgoing email. |

The ws-gateway names come from `RABBITMQ_QUEUE_PREFIX`, `SENTIMENT_QUEUE_PREFIX`
and `ALERT_QUEUE_PREFIX`; its exchanges and patterns can also be overridden
through env (`apps/ws-gateway/src/config/configuration.ts`). The Python
services keep theirs as constants next to the consumer.

## Known gaps

- **`prediction.exchange` has no consumer.** prediction-service publishes each
  prediction there, but nothing binds a queue, so RabbitMQ drops the messages.
  The frontend reads predictions over HTTP (`/api/v1/predictions/predict`).
  The publisher is kept as the hook for a future consumer, such as pushing
  predictions to clients through ws-gateway.

## Removed

These consumers were bound to exchanges or routing keys that no service
publishes to, so they never received a message:

- **sentiment-service:** `sentiment.news.queue` on `news.exchange` and
  `sentiment.price.queue` on `price.exchange`. News enters the service through
  its own collectors, not through RabbitMQ.
- **prediction-service:** `prediction.historical.queue` on
  `price.historical.#`. collector-price never sent historical data over
  RabbitMQ: `publishHistoricalData` was never called, and clients fetch
  history from Binance REST through ws-gateway instead.
