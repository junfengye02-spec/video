#!/bin/sh
# Run with a verified mise-studio-app image on the gateway host. No published
# ports, shared credentials, database access or background submission jobs.
set -eu
: "${MUSE_ORIGIN:?original HTTPS channel origin required}"
: "${APP_IMAGE:?verified studio image required}"
name=${BRIDGE_NAME:-muse-response}
docker run -d --name "$name" --network new-api-prod_new-api-prod-network \
  --restart unless-stopped --user 65534:65534 --cap-drop ALL --read-only \
  --security-opt no-new-privileges --pids-limit 64 --memory 512m \
  -e MUSE_ORIGIN --health-cmd 'python -c "import urllib.request; urllib.request.urlopen(\"http://127.0.0.1:8787/health\",timeout=2)"' \
  --health-interval 15s --health-timeout 4s --health-retries 3 \
  "$APP_IMAGE" python -m uvicorn server.app.provider.muse_bridge:create_app \
  --factory --host 0.0.0.0 --port 8787 --no-access-log --no-proxy-headers
