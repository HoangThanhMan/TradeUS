# Web

Next.js 16 / React 19 frontend: candlestick charts with drawing tools and
indicators, multi-chart and multi-timeframe layouts, a backtester, sentiment
and prediction panels, symbol alerts, and the admin screens for VIP requests.

## How it talks to the backend

| What | Where | Env var (baked in at build time) |
| --- | --- | --- |
| REST | API gateway, `/api/v1` | `NEXT_PUBLIC_API_URL` |
| Live prices | ws-gateway, Socket.IO namespace `/prices` | `NEXT_PUBLIC_PRICE_WS_URL` |
| Alerts | ws-gateway, `/alerts` | `NEXT_PUBLIC_ALERT_WS_URL` |
| Sentiment updates | ws-gateway, `/sentiment` | `NEXT_PUBLIC_SENTIMENT_WS_URL` |

The chatbot goes through the Next route handler `app/api/chatbot/route.ts`,
which calls chat-agent-service on the server side (`CHAT_AGENT_SERVICE_URL`,
`CHAT_AGENT_TIMEOUT_MS`), so the browser never sees that service's address.

## Layout

```
app/            routes (App Router): dashboard, multi-chart, multi-timeframe,
                backtest, alerts, subscriptions, profile, vip-register, admin, auth
src/components  chart tools, toolbars, page panels
src/hooks       data and WebSocket hooks (useChartData, useRealtimeTicker, ...)
src/services    REST clients, one per backend service
src/types       shared front-end types
src/utils       backtest engine, chart helpers
```

## Run

```bash
npm install                                         # from the repo root
npm run build --workspace=@tradeus/shared-types
npm run dev --workspace=web                         # http://localhost:3000
```

Without overrides the app expects the backend from `docker-compose.dev.yml`:
REST straight to the gateway on `http://localhost:3001/api/v1`, WebSockets
through nginx on `http://localhost`.

## Check

```bash
npm test --workspace=web                            # the backtest engine
(cd apps/web && npx tsc --noEmit)
```
