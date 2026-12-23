FROM nginx:alpine-slim@sha256:16e1ee2677b0d3bd86f318c5d92e53e77fd84ee60a51313f712b805367059865
# Canonical base OS security refresh
RUN apk upgrade --no-cache
COPY . /usr/share/nginx/html/api/docs/
