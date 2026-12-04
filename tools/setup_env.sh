#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"

if [ ! -e .env ]; then
  (umask 077 && cp .env.example .env)
fi
command -v uv >/dev/null || { echo "uv is required"; exit 1; }
if command -v harbor >/dev/null || [ -n "${HARBOR:-}" ]; then
  echo "Harbor is available"
else
  echo "Install the pinned evaluator with uv tool install harbor==0.20.0 --with websockets"
fi
if docker info >/dev/null 2>&1; then
  echo "Docker is ready"
else
  echo "Start OrbStack or another Docker engine"
fi
if command -v ollama >/dev/null && ollama list >/dev/null 2>&1; then
  echo "Ollama is ready"
else
  echo "Start Ollama for local model checks"
fi
if [ -n "${HF_TOKEN:-}" ] || grep -Eq '^HF_TOKEN=.+$' .env; then
  echo "HF_TOKEN is configured. Dataset access is checked by the eval runner"
else
  echo "Set HF_TOKEN after accepting access to the PLE dataset"
fi
