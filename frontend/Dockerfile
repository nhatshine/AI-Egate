# Build the reviewed NV03 bundle first: npm ci && npm run build && npm run check:production.
# No Node runtime, development server or frontend source modification is needed here.
ARG CADDY_IMAGE=caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
FROM ${CADDY_IMAGE}
COPY docker/caddy/Caddyfile /etc/caddy/Caddyfile
COPY frontend/dist /srv
USER 10001:10001
EXPOSE 8443
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=3 \
    CMD test -s /srv/index.html && nc -z -w 2 127.0.0.1 8443 || exit 1
CMD ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
