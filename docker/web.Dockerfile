# Static dashboard and admin console served over local HTTPS.
FROM node:22-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070 AS builder
WORKDIR /app
COPY package.json package-lock.json .npmrc ./
COPY apps/web/package.json apps/web/package.json
RUN npm ci --no-audit --no-fund && rm -rf .cache
COPY apps/web apps/web
# Public values compiled into the bundle; never pass a secret as a VITE_ argument.
ARG VITE_API_BASE_URL=https://127.0.0.1:8000
ARG VITE_APP_TITLE=InferLab
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL VITE_APP_TITLE=$VITE_APP_TITLE
RUN npm run build

FROM nginxinc/nginx-unprivileged:stable-alpine@sha256:f5116ed4606f3eb015dd4a8e28cb9b351476dc0ad4bc6e9f93b19cec130cdf03
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/apps/web/dist /usr/share/nginx/html
# Same uid as the API: the generated TLS key is readable by its owner only (0600).
USER 10001:10001
EXPOSE 8443
