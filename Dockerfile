# The HttpArena app, built from this checkout.
FROM debian:trixie AS build
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl clang lld git libc6-dev \
    && rm -rf /var/lib/apt/lists/*
ARG BLOOD_VERSION=0.0.21
RUN curl -fsSL -o /tmp/install.sh https://raw.githubusercontent.com/anomalyco/blood/v${BLOOD_VERSION}/tools/install/install.sh \
    && sh /tmp/install.sh --version ${BLOOD_VERSION}
ENV PATH=/root/.blood/bin:$PATH
WORKDIR /app
# Manifests first, so a change to the code does not fetch the toolchain and its packages again.
COPY workspace.blood package.lock ./
COPY pkg/bloodline/package.blood pkg/bloodline/
COPY pkg/tls13/package.blood pkg/tls13/
COPY pkg/tlscore/package.blood pkg/tlscore/
COPY arena/package.blood arena/
COPY examples ./examples
COPY bench/greeter ./bench/greeter
RUN blood pkg fetch
COPY pkg ./pkg
COPY arena ./arena
RUN blood build arena.main -o /server

FROM debian:trixie-slim
COPY --from=build /server /server
EXPOSE 8080 8081 8082 8443
CMD ["/server"]
