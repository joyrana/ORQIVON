# Web workspace: build static assets, serve with nginx, proxy /api to the API service.
FROM node:24-alpine AS build
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web ./
RUN npm run build

# Unprivileged variant: runs as uid 101 with its pid file in /tmp, so the root filesystem can be
# read-only under Kubernetes.
FROM nginx/nginx-unprivileged:1.30-alpine
# Security fixes published since the base image was built.
USER root
RUN apk upgrade --no-cache
USER 101
COPY infrastructure/docker/security-headers.conf /etc/nginx/security-headers.conf
COPY infrastructure/docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html
COPY LICENSE NOTICE THIRD_PARTY_NOTICES.md /usr/share/doc/agentic-sdlc/
EXPOSE 8080
