#!/usr/bin/env bash
# JEV launcher — activates env, loads your API key, runs the agent.
# Put your NVIDIA key in ~/.jev_keys  (one line:  NVIDIA_API_KEY=nvapi-xxxx )
# or export it yourself before calling this script.
set -e
cd "$(dirname "$0")"

source ~/miniforge3/etc/profile.d/conda.sh
conda activate jev

if [ -f "$HOME/.jev_keys" ]; then
  set -a; source "$HOME/.jev_keys"; set +a
fi

if [ -z "$NVIDIA_API_KEY" ]; then
  echo "❌ NVIDIA_API_KEY not set."
  echo "   Fix: echo 'NVIDIA_API_KEY=nvapi-xxxx' > ~/.jev_keys"
  exit 1
fi

exec python -u run.py
