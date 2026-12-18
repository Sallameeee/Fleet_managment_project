# syntax=docker/dockerfile:1
FROM node:22-bookworm-slim AS base
WORKDIR /app

FROM base AS dependencies
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM base AS build
COPY --from=dependencies /app/node_modules ./node_modules
COPY . .

# No NEXT_PUBLIC_* build arguments: the API address, map keys and feature flags
# are read when the container starts (write-env.mjs -> public/env.js), so this
# one image runs on our cloud and at every on-prem customer.
ENV NEXT_TELEMETRY_DISABLED=1
RUN DASHBOARD_STANDALONE=1 npm run build

FROM base AS runtime
# The server only needs node: remove npm (and its bundled packages) so its
# dependencies are not shipped or scanned as part of the running image.
RUN rm -rf /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/corepack \
    /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000

COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
COPY --from=build --chown=node:node /app/public ./public
COPY --from=build --chown=node:node /app/write-env.mjs ./write-env.mjs

USER node
EXPOSE 3000
ARG APP_VERSION=dev
ENV APP_VERSION=$APP_VERSION
LABEL org.opencontainers.image.version=$APP_VERSION

CMD ["sh", "-c", "node write-env.mjs && exec node server.js"]
