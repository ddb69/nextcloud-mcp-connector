#!/bin/bash
set -euo pipefail
case "${SSH_ORIGINAL_COMMAND:-}" in
  activate|verify) exec /usr/bin/python3 -I /home/ouroboros/.local/lib/nc-mcp/activate.py "$SSH_ORIGINAL_COMMAND" ;;
  *) exit 1 ;;
esac
