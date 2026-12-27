#!/bin/bash
set -euo pipefail
umask 077
case "$1" in
  activate) expected=deployed ;;
  verify) expected=verified ;;
  *) exit 1 ;;
esac
[[ "$SSH_HOST" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*$ && "$SSH_USER" == ouroboros ]]
[[ "$SSH_PORT" =~ ^[0-9]{1,5}$ ]] && (( 10#$SSH_PORT > 0 && 10#$SSH_PORT <= 65535 )) || exit 1
[[ "$(gh api "repos/$GITHUB_REPOSITORY/commits/$GITHUB_REF_NAME" --jq .sha)" == "$GITHUB_SHA" ]]
dir=$(mktemp -d "$RUNNER_TEMP/connector.XXXXXXXX")
trap 'rm -f "$dir/key" "$dir/hosts" "$dir/image.tar"; rmdir "$dir"' EXIT
printf '%s\n' "$SSH_PRIVATE_KEY" > "$dir/key"
printf '%s\n' "$SSH_KNOWN_HOSTS" > "$dir/hosts"
image=$(docker image inspect --format '{{.Id}}' "connector:$GITHUB_SHA")
[[ "$image" =~ ^sha256:[0-9a-f]{64}$ ]]
docker image save -o "$dir/image.tar" "$image"
digest=$(sha256sum "$dir/image.tar" | cut -d ' ' -f1)
audience="nc-mcp:$1:$GITHUB_SHA:$image:$digest"
token=$(curl --fail --silent --show-error --max-time 20 -G \
  -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" \
  --data-urlencode "audience=$audience" "$ACTIONS_ID_TOKEN_REQUEST_URL" | jq -er .value)
echo "::add-mask::$token"
echo "digest=$image" >> "$GITHUB_OUTPUT"
echo "$GITHUB_SHA $image archive=$digest" >> "$GITHUB_STEP_SUMMARY"
rc=0
status=$({ printf '%s %s %s %s\n' "$GITHUB_SHA" "$image" "$digest" "$token"; cat "$dir/image.tar"; } |
  ssh -F /dev/null -T -p "$SSH_PORT" -i "$dir/key" \
    -o BatchMode=yes -o IdentitiesOnly=yes -o IdentityAgent=none -o ConnectTimeout=15 \
    -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o UserKnownHostsFile="$dir/hosts" \
    "$SSH_USER@$SSH_HOST" "$1") || rc=$?
case "$status" in
  verified|deployed|rolled_back|rollback_failed) ;;
  *) status=unknown ;;
esac
echo "result=$status" >> "$GITHUB_OUTPUT"
echo "Transfer: $status" >> "$GITHUB_STEP_SUMMARY"
[[ "$rc" == 0 && "$status" == "$expected" ]]
