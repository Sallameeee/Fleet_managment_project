# syntax=docker/dockerfile:1
FROM node:22-bookworm-slim AS base
WORKDIR /app

FROM base AS dependencies
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM base AS build
COPY --from=dependencies /app/node_modules ./node_modules
COPY . .

# Next.js includes public environment values in the browser bundle at build time.
ARG NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
ARG NEXT_PUBLIC_DASHBOARD_URL
ARG NEXT_PUBLIC_MAPBOX_TOKEN
ARG NEXT_PUBLIC_GOOGLE_MAPS_API_KEY
ARG NEXT_PUBLIC_ALERTS_V2
ARG NEXT_PUBLIC_DEMO
ARG NEXT_PUBLIC_DESIGN
ARG NEXT_PUBLIC_RIDER_SETTINGS
ARG NEXT_PUBLIC_ROAD_SPEED_LIMITS
ARG NEXT_PUBLIC_ROUTE_WAYPOINTS
ARG NEXT_PUBLIC_SCHEDULE_AUTOFILL
ARG NEXT_PUBLIC_TRIPS
ENV NEXT_TELEMETRY_DISABLED=1
RUN DASHBOARD_STANDALONE=1 npm run build

FROM base AS runtime
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000

COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
COPY --from=build --chown=node:node /app/public ./public

USER node
EXPOSE 3000
CMD ["node", "server.js"]
