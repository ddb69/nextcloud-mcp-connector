#!/bin/bash
set -euo pipefail
[[ "${SSH_ORIGINAL_COMMAND:-}" == activate ]]
IFS= read -r -t 10 -n 73 digest
[[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]]
IFS= read -r -t 10 -n 2049 token
[[ -n "$token" && ${#token} -lt 2048 ]]
printf '%s\n%s\n' "$digest" "$token" | /usr/bin/python3 -I /home/ouroboros/.local/lib/nc-mcp/activate.py
