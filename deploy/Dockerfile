# Released NativeLink image plus two files. NativeLink itself is not rebuilt.
#
# Why a derived image:
# - The released image ships no CA certificates, so the S3/R2 store cannot
#   start (docs/RECON.md Q3). We copy Alpine's CA bundle in.
# - The config is baked in so the deployed container needs no config mount.
# TLS key material is NOT baked in. It is mounted at runtime
# (compose.yaml locally, [[files]] from secrets on Fly).

# Alpine 3.20 index digest, resolved 2026-12-01.
FROM alpine:3.20@sha256:d9e853e87e55526f6b2917df91a2115c36dd7c696a35be12163d44e6e2a4b6bc AS ca
RUN apk add --no-cache ca-certificates

# NativeLink v1.9.1 index digest (docs/RECON.md Q4).
FROM ghcr.io/tracemachina/nativelink:v1.9.1@sha256:47bcb8ea4c248192539db5d045ca3eae69cc8ae5a953c44b221eae7a9d16d4ad
COPY --from=ca /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
# Read by the S3 client's TLS setup (nativelink-store/src/common_s3_utils.rs:76-85 @ v1.9.1).
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
COPY config/cache.json5 /etc/nativelink/cache.json5
# The image entrypoint is the nativelink binary; its argument is the config path.
CMD ["/etc/nativelink/cache.json5"]
