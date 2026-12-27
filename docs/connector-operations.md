# Release and recovery of the AppAPI connector

## Required AppAPI configuration on managed upgrades

On 2026-12-27 the same container (revision `5c25088`) loaded the administrative
switches at 08:28 UTC. After the host reboot it logged a configuration transport
error at 10:48 UTC. Its one startup read returned an empty overlay and the server
remained healthy with defaults. The container supplied only `NC_MCP_PUBLIC_URL`
among connector variables. A later authenticated read returned HTTP 200 and
confirmed the stored Deck opt-in. The log cannot distinguish DNS, TLS, timeout
or upstream availability. The deployed helper matched the repository revision.
Tool discovery and read probes alone did not detect the lost policy.

AppAPI remains authoritative. Valid stored values override deployment settings,
then code defaults apply to unset keys. A lost read can also change Deck deletion,
file updates, Talk sending (default on), audit logging, OAuth policy and public URL.
No permission is copied from a previous process or hardcoded into the image.

1. Use the managed image for upgrades of an enabled registration. The CI image
   rehearsal and production build both select `--target managed`. A root-owned
   marker in that image makes the entrypoint set `NC_MCP_REQUIRE_ADMIN_CONFIG=1`
   on each start. The default build remains suitable for fresh registration.
2. Migration from 5c25088 requires only the authorized merge after green checks.
   Keep the installed helper, environment allowlist, state, volume and both
   switches unchanged. No new secret, service unit or host installation is needed.
   Restoring a legacy image also restores its original startup behavior.
3. Check startup logs for `AppAPI policy required=True` and the expected effective
   switches. A transport error, unsuccessful HTTP or OCS response or unreadable
   payload delays serving. Retries wait 1, 2, 4, 8, 16, then 30 seconds repeatedly.
   No socket opens with fallback permissions. Persistent failures keep the service
   unavailable and the existing promotion deadline triggers rollback during delivery.
   Check routing, certificates, registration and credentials on repeated failures.
4. Use this mode only on previously enabled installations. Initial AppAPI registration
   needs lifecycle endpoints before configuration reads are authorized (401).
   For an AppAPI-managed reinstall use the bootstrap workflow first, then reconcile
   the runtime and restore the managed upgrade contract. Avoid overlapping enable
   cycles. Restart the managed container under the normal approval process after
   changing settings. A separate Compose or systemd deployment must persist the same
   flag in its own service definition after bootstrap.
5. Verify health, authenticated reads and switch diagnostics after recreation.
   CI runs `tests/compat/admin_restart.py` in isolated containers with simulated
   AppAPI and Deck peers, including a failed first read, restart, recreation,
   completion readback and explicit denial. Never use an existing card as a probe.

## One approval for routine delivery

The owner's merge into protected main authorizes delivery. Leave both operational
switches on. No GitHub Environment, workflow dispatch, tag or second approval is
part of this path. On 2026-12-27 the repository listed zero Environments and the
four required checks below. The previous main run successfully deployed 5c25088.

| Control | Normal setting | When to stop |
| --- | --- | --- |
| Repository variable `CONNECTOR_DEPLOY` | `enabled` | Disable to suppress new deployment and notification jobs during maintenance. This cannot cancel a running transfer. |
| Host file `~/.local/lib/nc-mcp/enabled` | Present, mode 0600 | Remove from that path for independent emergency shutdown of delivery, helper maintenance or manual recovery. The helper checks before transfer and again before switching. |

A PR runs unit, image, exapp and integration without deployment. A protected main
push runs them again. Only when all pass does the serialized job check GitHub for
a merged PR targeting this repository's main with the exact push SHA. Missing or
unreadable evidence stops delivery. The job builds the managed image and checks
its startup mode before transfer. Both ends check the current main SHA. The host
takes its exclusive lock, verifies the signed transfer, checks the current service,
prepares the candidate and promotes it. Failures before cutover leave the service
alone. A failed switch, health check, authenticated probe or state save triggers
rollback and another health check. Notification runs separately.

## Exceptional host helper maintenance

Application changes belong in the image. Keep the restricted SSH command limited
to image operations. Never execute a helper supplied by a workflow on the host.
Only changes to the installed gate, activation code, probe or their contract need
a coordinated maintenance window.

1. Pause the repository switch, wait for any active deployment and disable the
   host marker. Confirm the lock is free. Do not interrupt a switch in progress.
2. From the approved revision verify the candidate files and their compatibility
   with the current and previous image and state. Use the installer below with the
   existing restricted public key. It holds both locks, stages and checks the files,
   saves the prior set under the private state directory and renames each file
   atomically. The set as a whole is not atomic. Keep delivery disabled on interruption.
3. Compare installed checksums with the reviewed files, verify the forced command
   and test the probe. On failure reinstall the previous reviewed set under the
   same locks and compare it with the saved copy. Keep gates closed until verified.
4. Restore the host marker first, then the repository switch. Reopening switches
   does not replay skipped pushes. Resume with the next approved merge.

## Audited topology

The ExApp runs as UID 10001 in the rootless Docker daemon of the service account
(UID 1004). AppAPI owns registration, runtime options and credentials. HaRP connects
to its own FRP client in the connector. Apache forwards /exapps/ to local HaRP.
Keep the existing public URL, registered version, hostname, host network, named
volume, AppAPI environment, restart policy and OOM adjustment. No production Compose
project exists. The Compose files in this repository are lab topologies.

The Dockerfile and deploy/activate.py define the image and runtime contract.
The helper accepts only the audited environment keys and transfers the AppAPI values
locally via a temporary mode-private directory on the runtime filesystem. Image
defaults come from the new image. The FRP client certificates and local CA directory
must be copied before start. start.sh regenerates frpc.toml. Never commit inspect
output, volume contents, credentials or certificate bundles.

Only use this procedure for compatible code-only updates with unchanged AppAPI
metadata, schema, data format and permissions. AppAPI registration updates and
migrations require a separate release decision. Never overlap an AppAPI redeploy,
certificate rotation or application update with this procedure. Validate the public
route and AppAPI registration again after first cutover. Check docker diff against
the known certificate paths, generated frpc.toml and temporary files before each
release. Resolve new manual edits in review. Do not patch live containers.

## First setup after owner approval

1. Apply deploy/main-protection.json to the repository's main branch protection
   endpoint only after checking current rules. Require the four GitHub Actions
   checks, current base, PR and resolved conversations. Zero additional approvals
   for solo work. No force pushes, deletion or admin bypass. Keep the existing PR.
2. As the existing rootless user ouroboros, verify sshd honors authorized_keys
   restrictions. Run `bash deploy/install.sh /secure/path/key.pub` from the reviewed
   checkout with the dedicated connector public key. Keep the existing SSH session
   open. The installer preserves other keys, refuses conflicting grants and adds
   only a restricted forced command. No extra account, sudo grant or Docker group.
   Test that this key rejects shells, forwarding, recovery and other commands.
   The restriction applies to this key. Other unrestricted sessions of the same
   account remain trusted and can change user-owned files. Install host helper updates only
   while both gates are off. Routine image updates keep both on.
3. As the daemon owner, provision a one-line JSON file named probe.json under
   ~/.local/state/nc-mcp with mode 0600. Set url to the existing public MCP endpoint
   and authorization to a complete Basic header for a dedicated limited Nextcloud
   reader with an app password and Deck access. Use a secret manager. Never reuse
   the personal interactive profile in unattended deployment. No OAuth refresh
   token is required. Rotate the app password under explicit approval, retest
   before revocation and stop on authentication failure.
4. As that owner, run `/usr/bin/python3 -I /home/ouroboros/.local/lib/nc-mcp/activate.py baseline`.
   No service stop. The helper saves the image, original inspect data, certificates
   and volume in a private staging directory, compares two volume captures, verifies
   checksums and SQLite integrity on both isolated copies, rejects extra WAL or journal files and promotes the completed backup. Run in a quiet window. Equality
   cannot guarantee database consistency under concurrent writes. For a database
   with active writers require an application-consistent snapshot before activation.
   Keep the private baseline directory, state and probe configuration in encrypted
   off-host backup. Include current Apache vhost, HaRP configuration, certificates
   and Nextcloud/AppAPI configuration in the host backup. Never restore unrelated
   components during connector rollback. Keep the baseline image locally for probes.
5. Check authenticated probe, signed SSH image import, recovery rehearsal and SMTP
   settings. Test that the restricted key cannot run arbitrary commands. Account for
   a brief interruption during the same-name switch. Do not enable either gate yet.

## Actions settings

Use repository secrets SSH_HOST, SSH_PORT, SSH_USER (ouroboros), SSH_PRIVATE_KEY
(dedicated), SSH_KNOWN_HOSTS (independently verified pin), MAIL_USERNAME and
MAIL_PASSWORD. As in Hydra, send from noreply@tharra.com to marco@tharra.com.
Use the two existing mail secrets in this repository. SMTP submission uses mail.tharra.com port 587 and verified STARTTLS.
Notification failure fails a separate job and cannot trigger rollback.
The main delivery job builds a local linux/amd64 image, saves it by ID without tags
and streams it over pinned SSH. No package push, external artifact or registry
credential is involved. Keep the independent upstream store/tag workflow out of
this process. Never trigger it to deploy this service.

The daemon owner needs system Python 3 with PyJWT and cryptography available
under /usr/bin/python3 -I, a synchronized clock, HTTPS access to GitHub's OIDC
keys and public commit API, and free space for the tar file and imported image.
The restricted key only invokes gate.sh. The first line carries the commit,
image ID, tar file SHA-256 and a short-lived GitHub OIDC token. Its audience
binds these values and the operation. Never log the header. The helper validates
the signature, lifetime, repository ID, workflow, event, hosted runner and
commit, then checks the tar file (512 MiB maximum), loads it privately, verifies
the labels and checks main again before promotion. Signature or network errors
stop delivery before cutover. No public transparency service is involved.

The historical verify path accepted a manually dispatched release.yml
on feature/deck-safe-deploy at the exact SHA in the service owner's verify-commit
file beside gate.sh. That temporary workflow is retired. Keep the pin absent.
The disposable image job now exercises promotion and recovery without host access.
Only ci.yml on a main push can authorize activate. Rollback uses retained local
images and does not depend on GitHub connectivity.

At first installation only, after activation approval, create the service owner’s marker with
`install -m 0600 /dev/null /home/ouroboros/.local/lib/nc-mcp/enabled` and set CONNECTOR_DEPLOY to
`enabled`. Only a protected main push with passing checks transfers the image. The activation
job serializes updates and rejects stale revisions. The host also locks. The job
summary binds commit to image ID and tar file checksum. No tags or store releases are triggered.
The next authorized merge can deploy. Do not replay old runs.

## Checks and recovery

The candidate is created and configured before the old container is stopped. The
original remains available by container ID under a retained name. Both share the
persistent volume and never intentionally run together. The helper verifies the
image and configuration, running state and Docker health. The baseline SDK checks
anonymous rejection, authenticated initialization, tool discovery, files_list
and deck_browse over HTTPS. Up to seven attempts, eight seconds apart, 30 seconds
per probe. Failed promotion attempts one rollback and repeats the checks. The
state.json file advances atomically on success. A failed rollback or lost SSH
result requires independent verification. Retained stopped containers include
secrets. Review retention and disk space manually, never globally prune.

For independent recovery, disable CONNECTOR_DEPLOY, as the daemon owner move
/home/ouroboros/.local/lib/nc-mcp/enabled outside that path, confirm no active release and log in over
SSH as the rootless daemon owner. Inspect state.json locally. Run **one** command.

```bash
# Last recorded good container after interruption or failed rollback
/usr/bin/python3 -I /home/ouroboros/.local/lib/nc-mcp/activate.py recover
# Prior release after a successful but defective deployment
/usr/bin/python3 -I /home/ouroboros/.local/lib/nc-mcp/activate.py previous
# Total loss only, with verified private baseline on a replacement daemon
/usr/bin/python3 -I /home/ouroboros/.local/lib/nc-mcp/activate.py rebuild
```

Rebuild refuses existing service names or volumes. Never remove live storage to
make this check pass. Restore host routing and AppAPI services independently first.
Container start precedes the public probe, so recovery can proceed when MCP is down.
If the helper itself is unavailable, under the same exclusive deploy.lock verify
both container IDs against state.json and transaction.json, then use the existing
rootless Docker context and the verified IDs in an admin session.

```bash
cd ~/.local/state/nc-mcp
exec 9>deploy.lock
flock -n 9 || exit 1
# Only if a failed candidate still occupies the name
docker stop "$FAILED_ID"
docker rename "$FAILED_ID" "retained-$FAILED_ID"
# Only if the selected original was renamed
docker rename "$GOOD_ID" nc_app_mcp_connector
docker start "$GOOD_ID"
docker inspect -f '{{.Image}} {{.State.Health.Status}}' "$GOOD_ID"
```

Reconcile state and independently verify the endpoint before reopening the gates.
Never log raw inspect output. The disposable CI rehearsal uses synthetic data and
a simulated probe failure. It exercises container rollback, successful promotion,
manual reversion and reconstruction from the saved image, certificates and volume.
