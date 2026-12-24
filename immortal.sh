#!/usr/bin/env bash
# JEV immortal supervisor — auto-respawns on crash.
# Clean exit (you said "go to sleep" / Ctrl-C) stops the loop.
cd "$(dirname "$0")"
source ~/miniforge3/etc/profile.d/conda.sh
conda activate jev
[ -f "$HOME/.jev_keys" ] && { set -a; source "$HOME/.jev_keys"; set +a; }
# keep C++ thread pools small (onnxruntime/CTranslate2 collision safety)
export OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2

while true; do
  python -u run.py
  code=$?
  echo "[supervisor] $(date '+%H:%M:%S') JEV exited code=$code" >> /tmp/jev_supervisor.log
  if [ "$code" -eq 0 ]; then
    echo "[supervisor] clean exit, standing down." >> /tmp/jev_supervisor.log
    break
  fi
  sleep 2
done
