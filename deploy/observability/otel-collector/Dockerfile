# The official image holds the collector only. A health check needs something that can ask it.
FROM otel/opentelemetry-collector:0.167.0
COPY --from=busybox:1.38.0-musl /bin/busybox /busybox
HEALTHCHECK --interval=10s --timeout=3s --start-period=30s --start-interval=1s --retries=3 \
    CMD ["/busybox", "wget", "-q", "-O", "/dev/null", "http://127.0.0.1:13133/"]
