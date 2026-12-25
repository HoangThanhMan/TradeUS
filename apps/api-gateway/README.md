# API Gateway

NestJS entry point for every REST call from the frontend. It issues and checks
JWTs, applies role checks, and forwards requests to the internal services over
HTTP. It owns no data itself.

All routes are served under the global prefix `/api/v1`.

## Responsibilities

- **Auth** (`/auth`): login, register, refresh, logout, current user. Login
  looks the user up through user-service and verifies the password here; the
  gateway then signs the access and refresh tokens.
- **Guards**: `JwtAuthGuard` and `RolesGuard` from `@tradeus/auth-shared` are
  registered globally, so every route needs a valid token unless it is marked
  `@Public()`, and `@Roles(UserRole.ADMIN)` restricts admin routes.
- **Proxy** (`src/proxy/controllers`): forwards to the internal services.

| Prefix | Upstream | Env var |
| --- | --- | --- |
| `/users`, `/admin`, `/vip` | user-service | `USER_SERVICE_URL` |
| `/sentiments`, `/collect` | sentiment-service | `SENTIMENT_SERVICE_URL` |
| `/predictions` | prediction-service | `PREDICTION_SERVICE_URL` |
| `/subscriptions` | symbol-subscription-service | `SUBSCRIPTION_SERVICE_URL` |

`GET /api/v1/health` is public and returns `{ status, service, timestamp }`.

### Who may call what

The Python services check nobody, so the rules below exist only here. They are
tested in `src/proxy/controllers/access.spec.ts`.

| Routes | Allowed |
| --- | --- |
| Reading `/sentiments` and `/predictions` | every logged-in user |
| `POST /sentiments/analyze`, `POST /sentiments/batch`, all of `/collect`, `POST /predictions/update-sentiment` | admins. A stored score moves the average everybody sees and can email its link to all subscribers |
| `/subscriptions` | the user in the token. Another `user_id` in the request is refused with 403 |
| `GET /subscriptions/symbol/:symbol/subscribers` | admins |

## Configuration

See `src/config/configuration.ts`.

| Variable | Default | Notes |
| --- | --- | --- |
| `PORT` | `3001` | |
| `JWT_SECRET` | none | Required. The service refuses to start if it is missing, empty, or still the `CHANGE_ME` placeholder (`src/config/env.validation.ts`) |
| `JWT_ACCESS_EXPIRY` | `15m` | |
| `JWT_REFRESH_EXPIRY` | `7d` | |
| `USER_SERVICE_URL` | `http://localhost:3010` | |
| `SENTIMENT_SERVICE_URL` | `http://localhost:8001` | |
| `PREDICTION_SERVICE_URL` | `http://localhost:8002` | |
| `SUBSCRIPTION_SERVICE_URL` | `http://localhost:8005` | |

## Run

From the repository root, the whole stack runs with
`docker compose -f docker-compose.dev.yml up`. To run only this service on the
host (the shared packages must be built first):

```bash
npm install
npm run build --workspace=@tradeus/shared-types --workspace=@tradeus/auth-shared
npm run start:dev --workspace=api-gateway
```

## Test

```bash
npm test --workspace=api-gateway             # unit
npm run test:e2e --workspace=api-gateway     # boots AppModule, hits /health
```
