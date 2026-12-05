# NativeLink Self-Hosted Setup (the GitHub App). Control plane only; the
# cache is a separate container (deploy/). Build from the repository root,
# because the app renders files from templates/:
#   docker build -f app/Dockerfile -t nativelink-setup .
# Credentials come from the environment at run time, never from the image:
#   APP_ID, PRIVATE_KEY, WEBHOOK_SECRET, GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET
# node:24-slim index digest, resolved 2026-12-02.
FROM node:24-slim@sha256:f3690d9da7fcdea20facb2f14f08cbd0f6e442164d8b4bae44f11e850597b48f
WORKDIR /srv/app
COPY app/package.json app/package-lock.json ./
# --ignore-scripts: no dependency install scripts run during the build.
# esbuild (used by tsx) finds its platform binary without its postinstall.
RUN npm ci --omit=dev --ignore-scripts && npm cache clean --force
COPY app/src ./src
COPY app/app.yml ./app.yml
COPY templates /srv/templates
ENV NODE_ENV=production \
    TEMPLATES_DIR=/srv/templates \
    HOST=0.0.0.0 \
    PORT=3000
USER node
EXPOSE 3000
CMD ["node", "--import", "tsx", "src/main.ts"]
