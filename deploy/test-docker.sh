#!/bin/sh
# Reproducible Linux/Docker verification. Does not publish an image or open ports.
set -eu

repo=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$repo"
revision=${WHALE_REVISION:-$(git rev-parse --short=12 HEAD)}
case "$revision" in
  ''|*[!a-zA-Z0-9_.-]*) echo "Invalid revision tag" >&2; exit 2 ;;
esac
image="little-whale-web:check-$revision"
container="little-whale-check-$$"
baseline="$container-baseline"
project="whale-verify-$$"
reports=${1:-"$repo/web/.artifacts/docker-check"}

cleanup() {
  result=$?
  trap - EXIT INT TERM
  if [ "$result" -ne 0 ]; then
    docker logs "$container" 2>/dev/null || true
  fi
  mkdir -p "$reports"
  docker cp "$container:/tmp/ui-check/." "$reports/" 2>/dev/null || true
  docker rm -f "$container" >/dev/null 2>&1 || true
  docker rm -f "$baseline" >/dev/null 2>&1 || true
  docker compose -p "$project" -f compose.test.yaml down >/dev/null 2>&1 || true
  exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "Verifying revision $revision"
docker compose config --quiet
if command -v node >/dev/null; then
  node --check web/app/static/app.js
else
  docker run --rm --read-only --network none \
    --mount "type=bind,src=$repo/web/app/static,dst=/src,readonly" \
    node:24-alpine node --check /src/app.js
fi
docker build --build-arg "PIP_INDEX_URL=${PIP_INDEX_URL:-https://pypi.org/simple}" -t "$image" .
# Docker can add init and bind-mount scaffolding even with a read-only root.
# Compare identical containers so these daemon-created paths are not mistaken
# for application writes; do not whitelist arbitrary directories or files.
VERIFY_TAG="check-$revision" docker compose -p "$project" -f compose.test.yaml run --no-deps --name "$baseline" verify true
baseline_changes=$(docker diff "$baseline" | LC_ALL=C sort)
VERIFY_TAG="check-$revision" docker compose -p "$project" -f compose.test.yaml run --no-deps --name "$container" verify

docker inspect --format 'user={{.Config.User}} read_only={{.HostConfig.ReadonlyRootfs}} published_ports={{json .HostConfig.PortBindings}} tmpfs={{json .HostConfig.Tmpfs}}' "$container"
echo "Checking writable layer against an idle container with identical mounts:"
changes=$(docker diff "$container" | LC_ALL=C sort)
if [ "$changes" != "$baseline_changes" ]; then
  printf 'Expected Docker scaffolding:\n%s\nActual changes:\n%s\n' "$baseline_changes" "$changes" >&2
  exit 1
fi
echo "No application writes to the container layer."
echo "Docker checks passed: $image"
echo "UI screenshots: $reports"
