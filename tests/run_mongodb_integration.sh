#!/usr/bin/env bash
# Run the real-MongoDB lease tests against a disposable, isolated container.
#
# Safety:
#   * random loopback port
#   * throwaway named Docker volume; no host path, no project volume
#   * no dotenv files and no application database
#   * the container and volume are removed on exit

set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="$PROJECT_ROOT/venv/bin/python"
MONGO_IMAGE="${MONGO_IMAGE:-mongo:latest}"
NAME="vakeel-mongo-it-$$-$(date +%s)"
VOLUME="${NAME}-data"
CONTAINER_STARTED=0

cleanup() {
    if [ "$CONTAINER_STARTED" -eq 1 ]; then
        docker rm -f "$NAME" >/dev/null 2>&1 || true
    fi
    docker volume rm -f "$VOLUME" >/dev/null 2>&1 || true
}
trap cleanup EXIT

PORT="$("$PYTHON" - <<'PY'
import socket

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1])
PY
)"

docker run --rm -d \
    --name "$NAME" \
    -p "127.0.0.1:${PORT}:27017" \
    -v "${VOLUME}:/data/db" \
    "$MONGO_IMAGE" >/dev/null
CONTAINER_STARTED=1

READY=0
for _ in $(seq 1 60); do
    if "$PYTHON" - "$PORT" <<'PY' >/dev/null 2>&1
import sys
from pymongo import MongoClient

port = int(sys.argv[1])
with MongoClient(
    f"mongodb://127.0.0.1:{port}", serverSelectionTimeoutMS=500
) as client:
    client.admin.command("ping")
PY
    then
        READY=1
        break
    fi
    sleep 1
done

if [ "$READY" -ne 1 ]; then
    echo "Disposable MongoDB did not become ready." >&2
    exit 1
fi

cd "$PROJECT_ROOT"
VAKEEL_TEST_MONGODB_URI="mongodb://127.0.0.1:${PORT}" \
    "$PYTHON" -m unittest tests.test_mongodb_integration -v
