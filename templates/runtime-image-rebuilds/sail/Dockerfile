# syntax=docker/dockerfile:1.7
FROM @@BASE_IMAGE@@ AS tools
ADD --checksum=sha256:@@NPM_SHA256@@ https://registry.npmjs.org/npm/-/npm-@@NPM_VERSION@@.tgz /tmp/npm.tgz
ADD --checksum=sha256:@@TAR_SHA256@@ https://registry.npmjs.org/tar/-/tar-@@TAR_VERSION@@.tgz /tmp/tar.tgz
# Sail installs an existing workspace. Only npm init uses the promzard
# scaffolding code. Pacote still requires tar's 7.x stream API.
RUN mkdir /tools && tar -xzf /tmp/npm.tgz --strip-components=1 -C /tools \
 && cd /tools/node_modules && rm -rf promzard init-package-json tar \
 && mkdir tar && tar -xzf /tmp/tar.tgz --strip-components=1 -C tar

FROM @@BASE_IMAGE@@
RUN apk upgrade --no-cache && apk add --no-cache bash git python3 make g++ \
 && rm -rf /usr/local/lib/node_modules/npm
COPY --from=tools /tools/ /usr/local/lib/node_modules/npm/
# Preserve the previous CLI dependency fixes and check package extraction.
RUN cd /usr/local/lib/node_modules/npm \
 && node -e 'for (const [pkg,v] of Object.entries({"brace-expansion":"5.0.12",undici:"6.29.1",tar:"@@TAR_VERSION@@"})) if(require("./node_modules/"+pkg+"/package.json").version!==v) throw Error(pkg)' \
 && npm --version && npm cache verify
