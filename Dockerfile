# Production image: Caddy serving the static page. Media lives on a Railway volume
# mounted at /srv/media (see railway.json / scripts/deploy.sh), not in the image.
FROM caddy:2-alpine

COPY Caddyfile /etc/caddy/Caddyfile
COPY index.html support.js /srv/
RUN mkdir -p /srv/media

EXPOSE 8080
