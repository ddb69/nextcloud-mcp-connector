# Connector delivery and recovery

## Scope and trust boundary

The existing Dockerfile builds the locked Python environment, starts the ExApp by default
and runs as UID 10001. The test, NC35, staging, OpenDesk and HaRP Compose files are
lab topologies. **Never use them to replace a live installation.** The delivery overlay
changes one image on a previously audited Compose service called `connector`.
This requires Linux amd64, Docker Compose v2, /usr/bin/docker, Python >=3.10,
an independent SSH administrator and a recoverable, persistent configuration.
If AppAPI manages this container, a different service name is used, or there is no
Compose project, stop before activation. First review a matching adapter or migration
with the owner. Never start a second connector against the same storage.

PR checks run without production credentials. After protection of main (required
review and passing unit, image, integration, exapp checks, no direct pushes), an
authorized merge triggers the same checks. Only a push to main in the named repository
with the variable CONNECTOR_DEPLOY set to enabled can publish. No tag is created.
The existing signed release workflow stays separate. CI publishes an amd64 image
to the existing GHCR package with the commit SHA, records the digest and passes only
the digest over SSH. The server accepts a fixed registry and image name. Restrict
package writers to trusted release principals. A stolen deployment key could select
another existing digest in this package. Disable the key and gate on compromise.
The server never executes code uploaded through the deployment SSH account.

## Mandatory preflight with the server owner

The live host has **not** been reconciled. Keep both gates closed until all of these
checks, including a restore rehearsal on an isolated copy, are signed off.
Use an administrator session independent of MCP. Never paste raw inspect output,
Compose rendering, environment values or file contents in issues, logs or chat.

```bash
docker compose ls
docker ps --format '{{.Names}} {{.Image}} {{.Ports}}'
read -r -p 'Verified connector container name: ' C
docker inspect -f '{{.Image}} {{.Config.User}} {{.HostConfig.RestartPolicy.Name}}' "$C"
docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}} {{index .Config.Labels "com.docker.compose.service"}} {{index .Config.Labels "com.docker.compose.project.config_files"}}' "$C"
docker inspect -f '{{range .Mounts}}{{println .Type .Source .Destination .RW}}{{end}}' "$C"
docker inspect -f '{{range $n, $_ := .NetworkSettings.Networks}}{{println $n}}{{end}}' "$C"
docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$C" | sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p'
docker diff "$C"
docker image inspect -f '{{.Id}} {{.RepoDigests}} {{.Architecture}}' "$(docker inspect -f '{{.Image}}' "$C")"
```

Compare all changed container paths (including Python modules, entrypoint, TLS,
FRP and health scripts), bind mounts and host files against the exact image and
repository revision. Inspect command, proxy rules, endpoint, DNS, authentication,
flags, port bindings, named volumes, networks, UID, secrets and effective configuration
privately. Check for running container edits even when the image tag matches.
Reconcile every unexplained change in review. Securely preserve originals and a
consistent backup of volumes, OAuth store, keys, certificates, Compose inputs and
proxy settings. Keep the existing instance serving. Reject anonymous volumes,
privileged containers, Docker socket mounts, writable host code or unreviewed migrations.
Include the reviewed non-secret host configuration in version control before enabling.
Use absolute stable bind paths and explicit existing network/volume names. Preserve
the original project name with top-level `name`. Keep secrets outside Git. Store each
approved configuration in a separate immutable root-owned directory. Do not overwrite
old files or rotate keys during a rollout. Rendered Compose drift blocks deployment.
Content of bind-mounted files requires a separate inventory. Recheck before each
configuration change. Deployments only replace the image.

## One-time setup after explicit authorization

From a trusted checkout of the reviewed revision as administrator, with uv already
installed and the host Python available, prepare the fixed helper and isolated SDK.
Review paths before running. Never execute these commands from CI.

```bash
set -eu
umask 077
D=/opt/nc-mcp
install -d -m 0700 "$D" "$D/configs" "$D/configs/base"
install -m 0600 deploy/activate.py deploy/probe.py deploy/image.yml pyproject.toml uv.lock "$D/"
install -o root -g root -m 0755 deploy/gate.sh /usr/local/sbin/nc-mcp-gate
(cd "$D" && uv sync --frozen --no-dev --no-install-project --python 3.13)
id nc-mcp-deploy >/dev/null 2>&1 || useradd --create-home --shell /bin/bash nc-mcp-deploy
id nc-mcp-deploy
install -d -o root -g root -m 0755 /etc/ssh/nc-mcp
printf '%s\n' 'nc-mcp-deploy ALL=(root) NOPASSWD: /usr/bin/python3 -I /opt/nc-mcp/activate.py' > "$D/sudoers"
visudo -cf "$D/sudoers"
install -m 0440 "$D/sudoers" /etc/sudoers.d/nc-mcp
```

Use a new locked-password account without Docker membership, other sudo grants,
other authentication paths or user-controlled initialization files. Restrict SSH
for this user with a reviewed Match block (check effective rules using sshd -T).
Install only the dedicated public key in /etc/ssh/nc-mcp/authorized_keys as root,
mode 0644, prefixed with `restrict`. Preserve existing administrator access.
Validate via `sshd -t` before an authorized reload. Test from a separate session.

```text
Match User nc-mcp-deploy
    AuthorizedKeysFile /etc/ssh/nc-mcp/authorized_keys
    AuthenticationMethods publickey
    ForceCommand /usr/local/sbin/nc-mcp-gate
    DisableForwarding yes
    PermitTTY no
    PermitUserRC no
Match all
```

Place the audited Compose inputs in configs/base/compose.yml and adjacent files.
Use a stable local baseline tag pinned to the running image, record its ID independently
and save an offline copy. Ensure the base service renders identically to the live service
apart from the immutable image reference. Do not continue with unpreserved container edits.

```bash
cd /opt/nc-mcp
ID=$(docker inspect -f '{{.Image}}' "$C")
TAG=nc-mcp-baseline:${ID#sha256:}
docker image tag "$ID" "$TAG"
docker image save -o "baseline-${ID#sha256:}.tar" "$TAG"
printf '{"image":"%s","config":"base"}\n' "$TAG" > baseline.json
printf 'base\n' > approved-config
```

Set probe.json (root 0600) via the host's secret manager with keys `url` (unchanged
public HTTPS MCP URL) and `authorization` (complete Authorization header value for
a dedicated least-privilege reader). No GitHub token or production user session here.
Confirm that an unauthenticated initialize returns 401/403. A short-lived OAuth token
requires secure renewal outside this helper before every deployment and recovery.
If no suitable authentication exists, keep deployment disabled pending a reviewed
renewal mechanism. Never enable an alternate auth mode to make a probe pass.
Check host access to GHCR, using read-only credentials in root's Docker credential
store only if required. Test the current configuration without replacing anything.

```bash
cd /opt/nc-mcp
.venv/bin/python -I probe.py
/usr/bin/python3 -I activate.py baseline
cat state.json
```

Baseline checks the running image and protocol and refuses to overwrite an existing
state. Inspect state locally only. Rehearse failed health, rollback and independent
restoration with isolated credentials and non-production storage. Recheck the proxy
routes to this exact instance and that no DNS, TLS or host security exceptions are needed.

## Actions settings and first release

Reuse repository secrets where already appropriate. Do not extract or replace values.

| Secret | Purpose |
| --- | --- |
| SSH_HOST, SSH_PORT | Verified server name and SSH port |
| SSH_USER | nc-mcp-deploy |
| SSH_PRIVATE_KEY | Dedicated key restricted to the gate |
| SSH_KNOWN_HOSTS | Host key verified independently, host or [host]:port for custom ports |
| MAIL_USERNAME, MAIL_PASSWORD | Existing SMTP submission account |

Use repository variables MAIL_FROM and MAIL_TO for approved sender and recipient.
Use Hydra's mail.tharra.com port 587 with validated STARTTLS. Confirm the existing
mail account permits the sender. No new account is required by the code. Automatic
GITHUB_TOKEN needs package write for publish only. Check Actions and package access.
The independent notify job reports run, attempt, time in Berlin, commit, digest,
activation and rollback outcome. A mail failure fails that job without rolling back.
For an interrupted SSH session, check state directly. A cancelled workflow cannot
guarantee delivery of mail.

Only with explicit owner authorization create the server gate using
`install -m 0600 /dev/null /opt/nc-mcp/enabled` and set CONNECTOR_DEPLOY to
`enabled` in Actions variables. The next reviewed main push can now deploy.
Changing the variable alone does not trigger a run. Do not rerun an old release.
Disable the variable and remove the server marker to suspend automation.

## Rollback and SSH recovery

GitHub serializes activations and rejects stale main revisions. The host also locks.
Before switching, the helper checks the old configuration, running image and MCP,
then pulls the digest. Compose updates only connector with --no-deps, no builds,
no volume deletion. Each check allows five attempts six seconds apart, a 25-second
probe limit, and checks container identity, running state and health if defined.
The SDK initializes, lists tools and reads one file listing and one Deck board page.
Failed activation or verification triggers exactly one attempt with the saved image
and configuration, followed by the same checks. No persistent data migration or
automatic volume restoration is attempted. state.json advances atomically only on
success. A failed rollback requires immediate administrator attention.

From an independent admin SSH session after disabling automation, verify the host and
state, then choose **one** recovery operation. No ChatGPT or working MCP required
to start the container. A failed external check still requires investigation.

```bash
cd /opt/nc-mcp
test ! -e enabled || mv enabled disabled
cat state.json
# Interrupted or failed deployment, restore last recorded good release
/usr/bin/python3 -I activate.py recover
# Alternatively, after a successful but defective release, restore previous
/usr/bin/python3 -I activate.py previous
```

If the helper itself is unavailable, acquire the same lock, select the verified
image/config pair from the protected backup, and restore only the connector.
Load the baseline image backup first with `docker image load -i PATH` if missing.

```bash
cd /opt/nc-mcp
exec 9>deploy.lock
flock -n 9 || exit 1
export CONNECTOR_IMAGE=$(python3 -c 'import json; print(json.load(open("baseline.json"))["image"])')
docker compose --project-directory "$PWD/configs/base" -f configs/base/compose.yml -f image.yml up -d --no-deps --no-build --pull never connector
.venv/bin/python -I probe.py
```

Compare the resulting image ID, network, proxy and storage with the original inventory.
Reconcile the state file under administrator review before enabling automation again.
Never use global pruning, compose down, or remove volumes.
