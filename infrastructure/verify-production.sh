#!/usr/bin/env bash
# Disposable local verification using Caddy's internal CA.
set -euo pipefail
work="$(mktemp -d)"
project="codepulse-tls-smoke-$(date +%s)-$$"
origin="https://codepulse.test:18443"

export CODEPULSE_API_IMAGE="${CODEPULSE_API_IMAGE:-codepulse-api:local}"
export CODEPULSE_WEB_IMAGE="${CODEPULSE_WEB_IMAGE:-codepulse-web:local}"
export CODEPULSE_DOMAIN=codepulse.test CODEPULSE_ACME_EMAIL=internal
export AUTH_PUBLIC_ORIGIN="$origin" CODEPULSE_HTTP_PORT=18080 CODEPULSE_HTTPS_PORT=18443
export CODEPULSE_BIND_ADDRESS=127.0.0.1
export CODEPULSE_POSTGRES_SECRET_FILE="$work/postgres" CODEPULSE_RUNTIME_SECRET_FILE="$work/runtime"
openssl rand -hex 24 > "$CODEPULSE_POSTGRES_SECRET_FILE"
openssl rand -hex 24 > "$CODEPULSE_RUNTIME_SECRET_FILE"
chmod 644 "$work/postgres" "$work/runtime"

stack=(docker compose -p "$project" --env-file .env.example -f compose.yaml -f compose.production.yaml)
cleanup() {
  code=$?
  if (( code != 0 )); then
    "${stack[@]}" ps -a || true
    "${stack[@]}" logs --tail=60 || true
  fi
  "${stack[@]}" down --volumes || true
  rm -rf -- "$work"
}
trap cleanup EXIT

"${stack[@]}" config --quiet
"${stack[@]}" up -d --no-build --wait --wait-timeout 180
"${stack[@]}" exec -T web nginx -t
"${stack[@]}" exec -T edge caddy validate --config /etc/caddy/Caddyfile
"${stack[@]}" cp edge:/data/caddy/pki/authorities/local/root.crt "$work/ca.crt"
curl_tls=(curl --noproxy '*' --silent --show-error --fail --cacert "$work/ca.crt"
  --resolve codepulse.test:18443:127.0.0.1)
"${curl_tls[@]}" "$origin/api/v1/health/ready" | jq -e '.database == "up"'
curl --noproxy '*' --silent --output /dev/null --write-out '%{redirect_url}\n' \
  --resolve codepulse.test:18080:127.0.0.1 http://codepulse.test:18080/ | grep '^https://codepulse.test'

"${curl_tls[@]}" "$origin/api/v1/auth/register" -D "$work/headers" -o "$work/user.json" \
  -H "Origin: $origin" -H 'Content-Type: application/json' \
  --data '{"email":"deployment-smoke@example.com","display_name":"Deployment Smoke","password":"ephemeral account password"}'
grep -qi '^set-cookie: codepulse_refresh=.*secure' "$work/headers"
jq -er '"Authorization: Bearer " + .access_token' "$work/user.json" > "$work/auth-header"
org_id=$("${curl_tls[@]}" "$origin/api/v1/organizations" -H "@$work/auth-header" \
  -H 'Content-Type: application/json' --data '{"name":"Deployment Smoke Team","slug":"deployment-smoke"}' \
  | jq -er 'select(.slug == "deployment-smoke").id')
scope="$origin/api/v1/organizations/$org_id"
job_id=$("${curl_tls[@]}" "$scope/models/training-jobs" -H "@$work/auth-header" -X POST | jq -er .id)
for ((attempt = 0; attempt < 75; attempt++)); do
  job=$("${curl_tls[@]}" "$scope/jobs/$job_id" -H "@$work/auth-header")
  status=$(jq -er .status <<< "$job")
  if [[ $status == succeeded ]]; then
    jq -e '.result.deployment == "candidate" and (.result.mlflow.run_id | length > 0)' <<< "$job"
    echo "Production topology verified over local HTTPS, including worker training and MLflow registration."
    exit 0
  fi
  if [[ $status == failed ]]; then
    jq -r .error_code <<< "$job" >&2
    exit 1
  fi
  sleep 2
done
echo "Worker smoke job did not complete within 150 seconds" >&2
exit 1
