# AWS EC2 Compose Deploy Bundle (004-containerized-compose-runtime)

This bundle is generated for state `004-containerized-compose-runtime` and is intended for compose-based demo rollout.

## Defaults

- Branch: `code/generated-state-004-containerized-compose-runtime`
- Environment label: `demo`
- Domain/FQDN hint: `demo.traderx.finos.org`
- Compose file: `containerized-compose/docker-compose.yml`

## Required runtime inputs

- `TRADERX_FQDN` (if no default domain was generated for this state)

## Optional runtime inputs

- `TRADERX_REPO_URL` (default: `https://github.com/finos/traderX.git`)
- `TRADERX_BRANCH` (default: generated-state branch for this state)
- `TRADERX_WORKDIR` (default: `$HOME/traderx`)
- `TRADERX_COMPOSE_PATH_REL` (default: `containerized-compose/docker-compose.yml`)
- `TRADERX_GHCR_COMPOSE_PATH_REL` (default: `runtime/ghcr/004-containerized-compose-runtime/docker-compose.ghcr.yml`)
- `TRADERX_COMPOSE_PROJECT_NAME` (default: `traderx-004-containerized-compose-runtime`)
- `TRADERX_DEPLOY_ENV` (default: `demo`)
- `TRADERX_SNAPSHOT`: full generated commit SHA, required by `--use-ghcr`; successful checks and image digests are verified before deployment.
- GitHub CLI authenticated for Actions read access and Python 3 are required by the verified GHCR deployment path.
- `TRADERX_IMAGE_TAG`: local runtime convenience only; verified deployment uses digests.
- `TRADERX_CORS_ALLOWED_ORIGINS` (default: `https://$TRADERX_FQDN,http://$TRADERX_FQDN,http://localhost:8080`)
- `TRADERX_PRUNE_DOCKER` (`1` enables protected image cleanup in `cleanup.sh`)
- `TRADERX_RUN_CLEANUP` (`1` runs cleanup before `upgrade.sh`)

## Dry-run examples

```bash
./runtime/deploy/aws-ec2-compose/deploy.sh --dry-run
TRADERX_SNAPSHOT='<full-generated-commit-sha>' ./runtime/deploy/aws-ec2-compose/deploy.sh --use-ghcr --dry-run
./runtime/deploy/aws-ec2-compose/upgrade.sh --dry-run
./runtime/deploy/aws-ec2-compose/cleanup.sh --dry-run
```

## Front Proxy Note

If you run an external NGINX in front of TraderX, include
`runtime/deploy/aws-ec2-compose/nginx.reverse-proxy.snippet.conf` in that front-proxy
server block. This generated snippet is state-aware and includes websocket routes
that match the emitted runtime ingress transport for this state.

## Host Setup

Before running deploy/upgrade, verify host prerequisites:

```bash
./runtime/deploy/aws-ec2-compose/host-setup-check.sh
```

Install missing prerequisites (or preview with dry-run):

```bash
./runtime/deploy/aws-ec2-compose/host-setup-install.sh --dry-run
./runtime/deploy/aws-ec2-compose/host-setup-install.sh
```

Canonical host prerequisites guidance:

- https://github.com/finos/traderX/blob/main/docs/spec-kit/aws-ec2-compose-prerequisites.md

## Public Repo Clone Default

Generated-state branches in `finos/traderX` are public. Default deploy flow uses:

```bash
git clone https://github.com/finos/traderX.git
```

Use token-authenticated clone URLs only when deploying from private forks/overlays.
