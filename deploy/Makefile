# NativeLink shared cache: local rehearsal and Fly.io deploy.
# Requires: docker (with compose), bazelisk, openssl, jq, curl. Deploy also needs flyctl.

SHELL := /bin/bash
COMPOSE := docker compose --env-file .env.local -f compose.yaml
LOCAL_CLIENT := .certs/local/clients/smoke
FLY_APP ?= $(shell sed -n 's/^app *= *"\(.*\)"/\1/p' fly.toml)
FLY_HOST ?= $(FLY_APP).fly.dev
FLY_CLIENT ?= .certs/fly/clients/$(CLIENT)
CLIENT ?= ci

.PHONY: up smoke reject restart-test down logs certs-local \
        fly-init certs-fly client reader deploy fly-secrets smoke-remote reject-remote gh-secrets bundle bundle-secret

# ---------- local ----------

.env.local:
	@umask 077; printf 'MINIO_ROOT_USER=nativelink\nMINIO_ROOT_PASSWORD=%s\n' "$$(openssl rand -hex 24)" > $@

certs-local:
	@./scripts/certs.sh init local
	@./scripts/certs.sh readers-init local
	@[ -f $(LOCAL_CLIENT)/client.crt ] || ./scripts/certs.sh client local smoke

up: .env.local certs-local
	$(COMPOSE) up -d --build
	@echo "waiting for http://127.0.0.1:8080/status"
	@for i in $$(seq 60); do \
	  curl -fsS http://127.0.0.1:8080/status >/dev/null 2>&1 && { echo "nativelink is up"; exit 0; }; sleep 1; \
	done; echo "nativelink did not become healthy" >&2; $(COMPOSE) logs --tail 30 nativelink; exit 1

smoke:
	./scripts/smoke.sh localhost:50051 $(LOCAL_CLIENT)

reject:
	./scripts/reject-test.sh localhost:50051 $(LOCAL_CLIENT)

# Restart only the cache container; the fast tier lives on the nl-data volume.
restart-test:
	$(COMPOSE) restart nativelink
	@for i in $$(seq 60); do curl -fsS http://127.0.0.1:8080/status >/dev/null 2>&1 && break; sleep 1; done
	./scripts/smoke.sh localhost:50051 $(LOCAL_CLIENT)

logs:
	$(COMPOSE) logs --tail 100 nativelink

down:
	$(COMPOSE) down

# ---------- Fly.io ----------

certs-fly:
	./scripts/certs.sh init fly $(FLY_HOST)
	./scripts/certs.sh readers-init fly

# New client certificate for the deployed cache: make client CLIENT=<name>
client:
	./scripts/certs.sh client fly $(CLIENT)

# Read-only client cert for agents and pull requests (port 8443, instance "pr").
reader:
	./scripts/certs.sh reader fly $(CLIENT)

# Push TLS material and bucket credentials as Fly secrets without printing them.
# Bucket credentials are read from $(R2_ENV) (NL_S3_ACCESS_KEY_ID, NL_S3_SECRET_ACCESS_KEY).
R2_ENV ?= $(HOME)/.config/nativelink-recon/r2.env
fly-secrets: certs-fly
	@{ \
	  printf 'TLS_SERVER_CRT_B64=%s\n' "$$(base64 < .certs/fly/server.crt | tr -d '\n')"; \
	  printf 'TLS_SERVER_KEY_B64=%s\n' "$$(base64 < .certs/fly/server.key | tr -d '\n')"; \
	  printf 'TLS_CLIENT_CA_B64=%s\n'  "$$(base64 < .certs/fly/client-ca.crt | tr -d '\n')"; \
	  printf 'TLS_READER_CA_B64=%s\n'  "$$(base64 < .certs/fly/reader-ca.crt | tr -d '\n')"; \
	  grep -E '^NL_S3_(ACCESS_KEY_ID|SECRET_ACCESS_KEY)=' $(R2_ENV); \
	} | fly secrets import --stage -a $(FLY_APP)
	@echo "secrets staged for $(FLY_APP)"

# One-time: app, volume, dedicated IPv4 (raw TCP needs one; $$2/month).
fly-init:
	fly apps create $(FLY_APP)
	fly volumes create nativelink_data --region iad --size 10 --yes -a $(FLY_APP)
	fly ips allocate-v4 --yes -a $(FLY_APP)

# --ha=false: exactly one Machine (the volume can attach to only one).
deploy: fly-secrets
	fly deploy --ha=false -a $(FLY_APP)

smoke-remote:
	./scripts/smoke.sh $(FLY_HOST):443 $(FLY_CLIENT)

reject-remote:
	./scripts/reject-test.sh $(FLY_HOST):443 $(FLY_CLIENT)

# Store a client cert for CI as GitHub repo secrets (values never printed):
#   make client CLIENT=ci && make gh-secrets CLIENT=ci
GH_REPO ?= devarispbrown/nativelink-shared-cache
gh-secrets:
	gh secret set NL_CA_CRT -R $(GH_REPO) < $(FLY_CLIENT)/ca.crt
	gh secret set NL_CLIENT_CRT -R $(GH_REPO) < $(FLY_CLIENT)/client.crt
	gh secret set NL_CLIENT_KEY -R $(GH_REPO) < $(FLY_CLIENT)/client.key
	gh variable set NL_CACHE_HOST -R $(GH_REPO) --body $(FLY_HOST)

# One-secret client bundle for the generated workflow (NATIVELINK_CLIENT_BUNDLE):
# CA certificate, client certificate, private key, in that order.
#   make bundle CLIENT=<name>
#   make bundle-secret CLIENT=<name> TARGET_REPO=<owner/repo>
bundle:
	@umask 077; cat $(FLY_CLIENT)/ca.crt $(FLY_CLIENT)/client.crt $(FLY_CLIENT)/client.key > $(FLY_CLIENT)/bundle.pem
	@echo "wrote $(FLY_CLIENT)/bundle.pem"

bundle-secret: bundle
	gh secret set NATIVELINK_CLIENT_BUNDLE -R $(TARGET_REPO) < $(FLY_CLIENT)/bundle.pem
