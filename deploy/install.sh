#!/bin/bash
# Run as the existing daemon owner, only after approval.
set -euo pipefail
umask 077
[[ $# == 1 && $(id -un) == ouroboros && $EUID == 1004 ]]
[[ $HOME == /home/ouroboros && -S /run/user/1004/docker.sock && -O /run/user/1004/docker.sock ]]
base=$HOME/.local/lib/nc-mcp
state=$HOME/.local/state/nc-mcp
keys=$HOME/.ssh/authorized_keys
[[ ! -e "$base/enabled" && -f "$keys" && -O "$keys" && ! -L "$keys" ]]
[[ $(stat -c %a "$keys") == 600 ]]
ssh-keygen -l -f "$1" >/dev/null
key=$(cat "$1")
[[ "$key" =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+$ ]]
entry="restrict,command=\"$base/gate.sh\" $key"
exec 9<>"$keys"
flock -n 9
# Never reuse a key with another grant or replace existing SSH access.
matches=$(grep -F -c -- "${key#* }" "$keys" || [[ $? == 1 ]])
if (( matches )); then
    [[ $matches == 1 ]] && grep -Fxq -- "$entry" "$keys" || exit 1
fi
install -d -m 0700 "$base" "$state"
exec 8>"$state/deploy.lock"
flock -n 8
[[ ! -e "$base/enabled" ]]
install -m 0500 deploy/gate.sh "$base/"
install -m 0400 deploy/activate.py deploy/probe.py "$base/"
if (( ! matches )); then
    printf '\n%s\n' "$entry" >> "$keys"
fi
echo "Connector key restricted. Activation remains disabled."
