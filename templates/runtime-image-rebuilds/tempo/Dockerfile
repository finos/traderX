FROM --platform=$BUILDPLATFORM @@GO_BUILDER_IMAGE@@ AS build
ARG TARGETARCH
ENV GOMEMLIMIT=512MiB GOMAXPROCS=2
RUN apk add --no-cache git
WORKDIR /src
RUN git init && git remote add origin @@SOURCE_REPOSITORY@@ \
 && git config core.sparseCheckout true \
 && printf '/*\n!/vendor/\n' > .git/info/sparse-checkout \
 && git fetch --filter=blob:none --depth=1 origin @@SOURCE_COMMIT@@ && git checkout --detach FETCH_HEAD \
 && git fetch --depth=1 origin tag @@SOURCE_TAG@@ \
 && test "$(git rev-parse @@SOURCE_TAG@@^{commit})" = @@SOURCE_COMMIT@@
# Collector 0.165 names formerly embedded receiver configuration fields.
# Preserve Tempo's authentication metadata behavior with the patched API.
RUN grep -q 'zipkinRecvCfg.IncludeMetadata' modules/distributor/receiver/shim.go \
 && grep -q 'jaegerRecvCfg.ThriftHTTP' modules/distributor/receiver/shim.go \
 && sed -i 's/zipkinRecvCfg.IncludeMetadata/zipkinRecvCfg.ServerConfig.IncludeMetadata/g; s/jaegerRecvCfg.ThriftHTTP/jaegerRecvCfg.Protocols.ThriftHTTP/g' modules/distributor/receiver/shim.go
ENV GOFLAGS=-mod=mod
RUN --mount=type=cache,target=/go/pkg/mod go get @@GO_DEPENDENCIES@@
RUN --mount=type=cache,target=/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
 CGO_ENABLED=0 GOOS=linux GOARCH=$TARGETARCH go build -p 1 -trimpath -ldflags "-X main.Version=@@VERSION@@ -X main.Revision=@@SOURCE_COMMIT@@" -o /out/tempo ./cmd/tempo
FROM @@BASE_IMAGE@@
COPY --from=build /out/tempo /tempo
