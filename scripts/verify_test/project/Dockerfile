FROM ghcr.io/rustcfml/rustcfml:v0.748.0@sha256:ab53cbfe628fe9318a5b3590adc321050ef19876561fe04ba6d82d0336b8150f
COPY --chown=nonroot:nonroot code/ /var/www/code/
USER nonroot
ENV RUSTCFML_WEBROOT=/var/www/code/www RUSTCFML_PORT=80
