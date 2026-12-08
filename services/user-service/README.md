# User Service

NestJS service that owns user accounts, roles, VIP status, VIP upgrade
requests and the payment QR configuration. Data lives in MongoDB, through the
schemas and base repository in `@tradeus/database`.

Clients do not call this service directly: the API gateway authenticates the
request and forwards it here. Routes have no global prefix.

## Endpoints

| Route | Guard | Purpose |
| --- | --- | --- |
| `POST /users` | none | Create a user (called by the gateway on register) |
| `GET /users` | JWT + admin | List users |
| `GET/PUT /users/:id` | JWT | Read / update a user |
| `DELETE /users/:id` | JWT + admin | Delete a user |
| `PUT /users/:id/password` | JWT | Change password |
| `PUT /users/:id/role`, `PUT /users/:id/vip` | JWT + admin | Change role / VIP status |
| `GET /users/internal/:id`, `GET /users/internal/by-email/:email` | none | Lookups used by the gateway during login |
| `GET /users/by-email/:email`, `GET /users/by-username/:username` | none | Lookups |
| `GET /users/check/email/:email`, `GET /users/check/username/:username` | none | Availability checks for registration |
| `/admin/qr-config`, `/admin/vip-requests/...` | JWT + admin | Payment QR and VIP request review |
| `POST /vip/request`, `GET /vip/config` | JWT | Submit a VIP request, read payment info |
| `GET /health` | none | `{ status, service, timestamp }` |

The routes without a guard assume the service is reachable only from inside
the Docker network.

## Configuration

| Variable | Default |
| --- | --- |
| `PORT` | `3010` |
| `MONGODB_URI` | `mongodb://localhost:27017/tradex` |
| `JWT_SECRET` | none: required, must match the gateway; the service refuses to start without it |

## Run

```bash
npm install
npm run build --workspace=@tradeus/shared-types --workspace=@tradeus/database --workspace=@tradeus/auth-shared
npm run start:dev --workspace=user-service
```

Create the admin account, or promote an existing one, with:

```bash
ADMIN_EMAIL=you@example.com ADMIN_PASSWORD='at-least-12-chars' \
  npm run seed:admin --workspace=user-service
```

`ADMIN_USERNAME` is optional (default `admin`). The script also needs
`MONGODB_URI` and `JWT_SECRET`, and never prints the password.

## Test

```bash
npm test --workspace=user-service            # unit
npm run test:e2e --workspace=user-service    # needs a reachable MongoDB (MONGODB_URI)
```
