#!/usr/bin/env bash
cd "$(dirname "$0")"
(sleep 1.5 && open "http://127.0.0.1:8000" 2>/dev/null || true) &
AGORA_HOST=127.0.0.1 ./start.sh
