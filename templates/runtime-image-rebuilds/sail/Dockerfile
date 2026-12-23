# syntax=docker/dockerfile:1.7
FROM @@BASE_IMAGE@@ AS tools
ADD --checksum=sha256:@@NPM_SHA256@@ https://registry.npmjs.org/npm/-/npm-@@NPM_VERSION@@.tgz /tmp/npm.tgz
ADD --checksum=sha256:@@TAR_SHA256@@ https://registry.npmjs.org/tar/-/tar-@@TAR_VERSION@@.tgz /tmp/tar.tgz
# Sail installs an existing workspace. Only npm init uses the promzard
# scaffolding code.
RUN mkdir /tools && tar -xzf /tmp/npm.tgz --strip-components=1 -C /tools \
 && cd /tools/node_modules && rm -rf promzard init-package-json tar \
 && mkdir tar && tar -xzf /tmp/tar.tgz --strip-components=1 -C tar

# npm/cli#10404. Sail uses npm ci on registry tarballs. Adapt only pacote's
# extractor to tar 8's input stream and completion promise. Keep its path,
# link, ownership and mode filters, and propagate extraction failures.
# Remove when the pinned npm supports tar 8 directly.
WORKDIR /tools
RUN node <<'NODE'
const fs = require('node:fs')
const path = 'node_modules/pacote/lib/fetcher.js'
const source = fs.readFileSync(path, 'utf8')
if (require('node:crypto').createHash('sha256').update(source).digest('hex') !==
    '97dbf9a402ad3329c517aa35928da4c115a2e3a77b51f513729a8e253ee1144a') {
  throw new Error('Recheck the pacote 21.5.2 adapter against the updated npm CLI')
}
const start = source.indexOf('  #extract (dest, tarball) {')
const end = source.indexOf('  // always ensure that entries', start)
if (start < 0 || end < 0) throw new Error('unexpected pacote extractor')
const extract = `  async #extract (dest, tarball) {
    const { Readable } = require('node:stream')
    const input = Readable.toWeb(Readable.from(tarball, { objectMode: false }))
    await tar.x({ ...this.#tarxOptions({ cwd: dest }), input })
    return {
      resolved: this.resolved,
      integrity: this.integrity && String(this.integrity),
      from: this.from,
    }
  }

`
fs.writeFileSync(path, source.slice(0,start) + extract + source.slice(end))
NODE

FROM @@BASE_IMAGE@@
RUN apk upgrade --no-cache && apk add --no-cache bash git python3 make g++ \
 && rm -rf /usr/local/lib/node_modules/npm
COPY --from=tools /tools/ /usr/local/lib/node_modules/npm/
# Preserve the previous CLI dependency fixes and check package extraction.
RUN cd /usr/local/lib/node_modules/npm \
 && node -e 'for (const [pkg,v] of Object.entries({"brace-expansion":"5.0.12",undici:"6.29.1",tar:"@@TAR_VERSION@@"})) if(require("./node_modules/"+pkg+"/package.json").version!==v) throw Error(pkg)' \
 && npm --version && npm cache verify

# Test the actual extractor, including a registry-style package/ prefix.
RUN set -eu; test_dir=$(mktemp -d); cd "$test_dir"; mkdir package; \
    echo '{"name":"sail-fixture","version":"1.0.0"}' > package/package.json; \
    tar -czf archive.tgz package; \
    node -e 'require("/usr/local/lib/node_modules/npm/node_modules/pacote").extract("file:archive.tgz", "installed").then(() => require("node:assert/strict").equal(require("./installed/package.json").name, "sail-fixture"))'; \
    cd /; rm -rf "$test_dir"
