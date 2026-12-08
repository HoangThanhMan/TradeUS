# Build stage
FROM node:20-alpine AS builder

WORKDIR /app

# Copy base tsconfig
COPY tsconfig.base.json ./ 

# Copy local packages first
COPY packages/amqp-client ./packages/amqp-client
COPY packages/shared-types ./packages/shared-types

# Build shared-types first
WORKDIR /app/packages/shared-types
RUN npm install && npm run build

# Build amqp-client
WORKDIR /app/packages/amqp-client
RUN sed -i 's|"@tradeus/shared-types": "\*"|"@tradeus/shared-types": "file:../shared-types"|g' package.json
RUN npm install && npm run build
# The whole package dir is copied into the runtime image; drop build/test-only deps.
RUN npm prune --omit=dev

# Back to main app directory - use services/collector-price structure to match tsconfig extends path
WORKDIR /app/services/collector-price

# Copy tsconfig.base.json to correct relative location (../../tsconfig.base.json from services/collector-price)
COPY tsconfig.base.json /app/tsconfig.base.json

# Copy service package files
COPY services/collector-price/package.json ./
COPY services/collector-price/tsconfig.json ./

# Update package.json to use local paths (adjusted for new working directory)
RUN sed -i 's|"@tradeus/amqp-client": "\*"|"@tradeus/amqp-client": "file:../../packages/amqp-client"|g' package.json && \
    sed -i 's|"@tradeus/shared-types": "\*"|"@tradeus/shared-types": "file:../../packages/shared-types"|g' package.json

# Install dependencies
RUN npm install

# Copy source code
COPY services/collector-price/src ./src

# Build
RUN npm run build

# Production stage
FROM node:20-alpine AS production

WORKDIR /app

# Copy local packages (already built)
COPY --from=builder /app/packages/amqp-client ./packages/amqp-client
COPY --from=builder /app/packages/shared-types ./packages/shared-types

# Copy package files
COPY services/collector-price/package.json ./

# Update package.json to use local paths
RUN sed -i 's|"@tradeus/amqp-client": "\*"|"@tradeus/amqp-client": "file:./packages/amqp-client"|g' package.json && \
    sed -i 's|"@tradeus/shared-types": "\*"|"@tradeus/shared-types": "file:./packages/shared-types"|g' package.json

# Install production dependencies only
RUN npm install --omit=dev

# Copy built files from builder (note: path changed due to WORKDIR change in builder)
COPY --from=builder /app/services/collector-price/dist ./dist

# Create non-root user
RUN addgroup -g 1001 -S nodejs && \
    adduser -S nodejs -u 1001

USER nodejs

# Health check
# collector-price has no HTTP server. It touches HEARTBEAT_FILE (default
# /tmp/collector-heartbeat) at most every 5 s while publishes to RabbitMQ
# succeed; the container is unhealthy once that is more than 60 s old.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD node -e "const t=Number(require('fs').readFileSync(process.env.HEARTBEAT_FILE||'/tmp/collector-heartbeat','utf8'));process.exit(Date.now()-t<60000?0:1)"

CMD ["node", "dist/main.js"]