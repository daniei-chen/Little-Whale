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
docker build -t "$image" .
docker run -d --name "$container" --init --read-only \
  --tmpfs /tmp:rw,size=512m,mode=1777 --shm-size 256m \
  --memory 1536m --pids-limit 256 --cap-drop ALL \
  --security-opt no-new-privileges:true \
  --mount "type=bind,src=$repo,dst=/checks,readonly" \
  -e PYTHONPATH=/app:/checks/web -e PYTHONUSERBASE=/tmp/test-deps \
  "$image"

docker exec -i "$container" python - <<'PY'
import json
import time
import urllib.request
for attempt in range(25):
    try:
        with urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3) as response:
            data = json.load(response)
        assert data['status'] == 'ok' and data['media_storage'] is False
        break
    except OSError:
        if attempt == 24:
            raise
        time.sleep(1)
for path, expected in [('/', b'id="parse-form"'), ('/static/app.js', b'parse-form'), ('/static/app.css', b'--blue')]:
    with urllib.request.urlopen('http://127.0.0.1:8000' + path, timeout=5) as response:
        assert response.status == 200 and expected in response.read()
        assert response.headers['Cache-Control'] == 'no-store'
print('Production container health, HTML, JS and CSS passed')
PY

# Test-only Python packages live in tmpfs and never alter the production image.
docker exec -w /checks/web "$container" sh -c \
  'python -m pip install --user --no-cache-dir -r requirements-dev.txt && python -m pip check && python -m pytest -q -p no:cacheprovider'
docker exec -w /checks/web "$container" python -m tests.browser_smoke --screenshots /tmp/ui-check

docker inspect --format 'user={{.Config.User}} read_only={{.HostConfig.ReadonlyRootfs}} published_ports={{json .HostConfig.PortBindings}} tmpfs={{json .HostConfig.Tmpfs}}' "$container"
echo "Writable-layer changes (must be empty):"
changes=$(docker diff "$container")
printf '%s' "$changes"
test -z "$changes"
echo "Docker checks passed: $image"
echo "UI screenshots: $reports"
