#!/usr/bin/env bash
# One-time model downloads for JEV (piper voice + hey_jarvis wake word).
set -e
cd "$(dirname "$0")"
mkdir -p jev/models

# ---- Piper voice (amy, medium) ----
if [ ! -f jev/models/en_US-amy-medium.onnx ]; then
  echo "▸ downloading piper voice..."
  curl -sL --fail -o jev/models/en_US-amy-medium.onnx \
    "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/amy/medium/en_US-amy-medium.onnx"
  curl -sL --fail -o jev/models/en_US-amy-medium.onnx.json \
    "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/amy/medium/en_US-amy-medium.onnx.json"
else
  echo "✓ piper voice already present"
fi

# ---- openWakeWord: hey_jarvis ----
if [ ! -f jev/models/hey_jarvis_v0.1.onnx ]; then
  echo "▸ downloading hey_jarvis wake word model..."
  curl -sL --fail -o jev/models/hey_jarvis_v0.1.onnx \
    "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/hey_jarvis_v0.1.onnx"
else
  echo "✓ wake word model already present"
fi

echo "✅ all models downloaded."
