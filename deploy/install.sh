#!/bin/bash
# Run only from a reviewed root-owned directory, with the approved public key.
set -euo pipefail
umask 077
[[ $EUID == 0 && $# == 1 && ! -e /opt/nc-mcp/enabled ]]
[[ $(id -u ouroboros) == 1004 && -S /run/user/1004/docker.sock ]]
ssh-keygen -l -f "$1" >/dev/null
key=$(cat "$1")
[[ "$key" =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+$ ]]
user=nc-mcp-deploy
base=/opt/nc-mcp
home=$base/login
if ! id "$user" >/dev/null 2>&1; then
    useradd --system --no-create-home --home-dir "$home" --shell /bin/bash --user-group "$user"
fi
[[ $(id -Gn "$user") == "$user" ]]
[[ $(getent passwd "$user" | cut -d: -f6,7) == "$home:/bin/bash" ]]
[[ $(passwd -S "$user" | awk '{print $2}') == L ]]
install -d -o root -g root -m 0755 "$base" "$home" "$home/.ssh"
install -o root -g root -m 0755 deploy/gate.sh "$base/gate.sh"
install -o root -g root -m 0644 deploy/activate.py deploy/probe.py "$base/"
sudo -u ouroboros /usr/bin/install -d -m 0700 /home/ouroboros/.local/state/nc-mcp
tmp=$(mktemp -d)
trap 'rm -f "$tmp/rule" "$tmp/key"; rmdir "$tmp"' EXIT
printf '%s\n' 'nc-mcp-deploy ALL=(ouroboros) NOPASSWD: /usr/bin/python3 -I /opt/nc-mcp/activate.py' > "$tmp/rule"
printf 'restrict,command="/opt/nc-mcp/gate.sh" %s\n' "$key" > "$tmp/key"
visudo -cf "$tmp/rule"
for pair in "rule:/etc/sudoers.d/nc-mcp" "key:$home/.ssh/authorized_keys"; do
    dest=${pair#*:}
    if [[ -e "$dest" ]]; then cmp -s "$tmp/${pair%:*}" "$dest"; fi
done
install -o root -g root -m 0440 "$tmp/rule" /etc/sudoers.d/nc-mcp
install -o root -g root -m 0644 "$tmp/key" "$home/.ssh/authorized_keys"
echo "Restricted account prepared. Activation remains disabled."
