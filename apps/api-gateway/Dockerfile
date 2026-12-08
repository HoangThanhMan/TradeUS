# Build stage
FROM node:20-alpine AS builder

WORKDIR /app

# Copy base tsconfig
COPY tsconfig.base.json ./

# Copy local packages first
COPY packages/shared-types ./packages/shared-types
COPY packages/auth-shared ./packages/auth-shared

# Build shared-types first (dependency for other packages)
WORKDIR /app/packages/shared-types
RUN npm install && npm run build

# Build auth-shared
WORKDIR /app/packages/auth-shared
RUN sed -i 's|"@tradeus/shared-types": "\^1.0.0"|"@tradeus/shared-types": "file:../shared-types"|g' package.json
RUN npm install --legacy-peer-deps && npm run build

# Back to main app directory - use apps/api-gateway structure to match project path
WORKDIR /app/apps/api-gateway

# Copy tsconfig.base.json to correct relative location
COPY tsconfig.base.json /app/tsconfig.base.json

# Copy service package files
COPY apps/api-gateway/package.json ./
COPY apps/api-gateway/tsconfig.json ./
COPY apps/api-gateway/tsconfig.build.json ./
COPY apps/api-gateway/nest-cli.json ./

# Update package.json to use local paths
RUN sed -i 's|"@tradeus/shared-types": "\^1.0.0"|"@tradeus/shared-types": "file:../../packages/shared-types"|g' package.json && \
    sed -i 's|"@tradeus/auth-shared": "\^1.0.0"|"@tradeus/auth-shared": "file:../../packages/auth-shared"|g' package.json

# Install dependencies
RUN npm install --legacy-peer-deps

# Copy source code
COPY apps/api-gateway/src ./src

# Build
RUN npm run build

# Production stage
FROM node:20-alpine AS production

WORKDIR /app

# Copy local packages (already built)
COPY --from=builder /app/packages/shared-types ./packages/shared-types
COPY --from=builder /app/packages/auth-shared ./packages/auth-shared

# Gỡ bản @nestjs LỒNG bên trong packages/*.
#
# auth-shared khai báo @nestjs/common và @nestjs/core trong "dependencies" (đúng
# ra phải là peerDependencies), nên npm cài một bản riêng vào
# packages/auth-shared/node_modules, và COPY ở trên bê nguyên bản đó vào image.
# Hậu quả: RolesGuard trong auth-shared nhận `Reflector` từ bản lồng, còn Nest
# của app cung cấp `Reflector` từ /app/node_modules — hai class khác nhau nên DI
# không khớp token:
#
#   Nest can't resolve dependencies of the RolesGuard (?).
#   Please make sure that the argument Reflector at index [0] is available.
#
# Xoá đi thì Node resolve ngược lên /app/node_modules/@nestjs, chỉ còn một bản.
RUN rm -rf packages/auth-shared/node_modules/@nestjs \
           packages/shared-types/node_modules/@nestjs

# Copy package files
COPY apps/api-gateway/package.json ./

# Update package.json to use local paths
RUN sed -i 's|"@tradeus/shared-types": "\^1.0.0"|"@tradeus/shared-types": "file:./packages/shared-types"|g' package.json && \
    sed -i 's|"@tradeus/auth-shared": "\^1.0.0"|"@tradeus/auth-shared": "file:./packages/auth-shared"|g' package.json

# Install production dependencies only
RUN npm install --omit=dev --legacy-peer-deps

# Copy built files from builder
COPY --from=builder /app/apps/api-gateway/dist ./dist

# Create non-root user
RUN addgroup -g 1001 -S nodejs && \
    adduser -S nodejs -u 1001

USER nodejs

# Expose port
EXPOSE 3001

# Health check
# Real probe of the HTTP health route (Node 20 ships fetch, so no extra tool).
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:'+(process.env.PORT||3001)+'/api/v1/health').then(r=>process.exit(r.ok?0:1),()=>process.exit(1))"

CMD ["node", "dist/main.js"]
