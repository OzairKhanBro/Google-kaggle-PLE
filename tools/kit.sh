#!/usr/bin/env bash
# Runs the upstream PLE kit against this entry (docs/runbook.md).
#
#   tools/kit.sh                 # kit check --cancel-test (default)
#   tools/kit.sh build           # kit build only (prints bundle size)
#   tools/kit.sh check --no-smoke
#
# Local smoke: KIT_LOCAL_MODEL=gemma4:26b tools/kit.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
KIT="$ROOT/upstream/ple"
cmd="${1:-check}"
shift || true

args=()
entry="$ROOT"
if [ -n "${KIT_LOCAL_MODEL:-}" ]; then
  [[ "$KIT_LOCAL_MODEL" =~ ^[a-zA-Z0-9_./:-]+$ ]] || { echo "Invalid KIT_LOCAL_MODEL" >&2; exit 2; }
  stage="$(mktemp -d)"
  trap 'rm -rf -- "$stage"' EXIT
  entry="$stage/entry"
  mkdir "$entry"
  git -C "$ROOT" ls-files -z --cached --others --exclude-standard |
    tar -C "$ROOT" -cf - --null -T - | tar -C "$entry" -xf -
  sed -e '/^model_api:/d' -e '/^model_base_url:/d' \
    -e 's/^  STAMP_EFFORT_BUILD: .*/  STAMP_EFFORT_BUILD: "low"/' \
    -e '/^env:/a\
  STAMP_EFFORT_PLAN: "low"\
  STAMP_EFFORT_VERIFY: "low"
' "$ROOT/submission.yaml" > "$entry/submission.yaml"
  printf '\nmodel_api: openai-compatible/%s\nmodel_base_url: https://llm.example.org/v1\n' \
    "$KIT_LOCAL_MODEL" >> "$entry/submission.yaml"
  KIT_MODEL_BASE_URL="${KIT_MODEL_BASE_URL:-http://localhost:11434/v1}"
  if [ -z "${KIT_ENV_FILE:-}" ]; then
    KIT_ENV_FILE="$stage/local.env"
    (umask 077 && printf 'MODEL_API_KEY=ollama-local\n' > "$KIT_ENV_FILE")
  fi
fi
if [ "$cmd" = "check" ]; then
  args+=(--cancel-test)
  [ -n "${KIT_MODEL_BASE_URL:-}" ] && args+=(--model-base-url "$KIT_MODEL_BASE_URL")
  [ -n "${KIT_ENV_FILE:-}" ] && args+=(--env-file "$KIT_ENV_FILE")
fi

cd "$KIT"
uv run python -m kit "$cmd" "$entry" "${args[@]}" "$@"
