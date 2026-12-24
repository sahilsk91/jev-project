#!/usr/bin/env bash
# JEV overlay launcher — the phone-call UI
source ~/miniforge3/etc/profile.d/conda.sh
conda activate jev
[ -f "$HOME/.jev_keys" ] && { set -a; source "$HOME/.jev_keys"; set +a; }
export DISPLAY=${DISPLAY:-:0}
export OMP_NUM_THREADS=2
cd "$(dirname "$0")"
exec python -u overlay.py
