#!/bin/bash
set -eu
IFS= read -r -t 10 -n 73 digest
[[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]]
printf '%s\n' "$digest" | sudo -n /usr/bin/python3 -I /opt/nc-mcp/activate.py
