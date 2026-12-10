# Reliability, delivery pipeline and operational practices

## CI gates

Required checks before considering a production release: formatting, lint, static types, deterministic tests, integration/e2e acceptance, dependency/security scanning, isolation tests, license audits, migration rehearsal and deploy smoke test. GitHub Actions must use scoped permissions and pinned reviewed actions; prevent unreviewed PRs from exposing secrets.

The initial public preview has a dedicated workflow in .github/workflows/preview-checks.yml. Status and complete code coverage must be verified from actual GitHub Actions runs; do not infer that Vercel deploy success means CI success.

## Staged frontend release

There are exactly two logical stages: **Dev** and **Production**. The previous
managed QA/pre-production chain and its Vercel-token deploy helper are retired.
This path uses the existing GitHub/Vercel integration and the existing production
Supabase project; it creates no paid service, database project or custom domain.
Availability and exercised results belong in [STATUS.md](STATUS.md).

| Stage | Runtime and data | Release gate |
| --- | --- | --- |
| Dev | Local/CI Supabase with disposable accounts, SQL/RLS tests, real browser and worker integration; Vercel PR previews are guest-only by default | Required PR checks, including security, Python matrix, Docker and browser/auth checks |
| Production | Existing Vercel frontend and Supabase identity/collaboration; hosted execution is deliberately off | Approved merge into protected `main`, then read-only verification of the Git-promoted frontend |

Vercel calls Dev deployments **Preview**. That provider label is not a third
product stage. Dev does not provide an always-on shared hosted database:
authenticated integration runs in isolated local/CI services, not against
production. Free-plan quotas and pauses still apply; this is not an uptime SLA
or permission to evade provider limits.

### Explicit build configuration

`VITE_ORYVETA_STAGE` accepts only `dev` or `production`. Local builds default to
Dev. Vercel's `preview`/`development` targets map to Dev; the retired product
stage names are refused, not silently aliased.

Dev has no implicit backend. For local/CI integration, supply
`VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY` together from that
isolated stack. A partial pair, privileged key or production project in Dev
is refused. Deployed previews may not point users at a loopback backend.
Unconfigured previews retain guest briefs/storyboards and no hosted Auth client.

Vercel runs `node studio/scripts/vercel-build.mjs` from `apps/web`. Only a
Production Git build whose provider, repository, branch and commit match the
reviewed `apps/web/studio/production.json` can load that profile. The profile
contains the already-public browser key and origins, never a service-role key,
user session or deploy token. Conflicting explicit configuration fails the build.
The production backend must also match the checked-in CSP; no wildcard
Supabase policy is introduced. Dev never borrows this production profile.

`VITE_ORYVETA_EXECUTION_ENABLED` is an explicit boolean string. Configured local
Dev defaults on for its integration tests; unconfigured Dev stays off.
Production receives `false` from the reviewed profile. With execution off, the
hosted runtime panels are not mounted, so the browser does not submit or poll
runtime work. Sign-in, project metadata, membership, private conversations and
the separate self-hosted local engine remain available. This is a UI/operator
policy, not an authorization boundary or a command to stop an existing worker;
database RLS and worker grants remain authoritative.

Every build emits credential-free **release manifest v2** at `release.json`
(`/studio/release.json` for the local API): stage, commit, backend origin/project,
Auth configuration and `execution_enabled`. These are declared bindings,
not proof of worker health. Private engine receipts keep their separate v1
contract; old release manifests and old stage names are rejected by the canary.

### Git-driven production delivery

Keep `main` protected by PRs, up-to-date branches, conversation resolution and
the nine existing CI/browser checks, enforced for administrators. A reviewed
merge is frontend release approval. The Vercel Git integration then builds and
deploys `main`; no Vercel CLI token, additional managed stage project or custom
environment entitlement is needed. Independent peer review still requires
another qualified maintainer; a sole owner's approval is not independent review.

The `Production verification` workflow (`release.yml`) runs on `main` pushes.
It uses a bounded 600-second deployment wait budget, then checks
the exact production binding, execution policy, public/deep-link routes, CSP,
reserved backend-path 404s and reachable Auth settings with a UI-supported
sign-in provider. Once the expected commit is served, defects fail immediately
rather than being retried into a pass. It performs bounded GETs only and
does not prove OAuth consent, external email delivery or worker availability.

To repeat the read-only check:

```sh
gh workflow run release.yml --repo suhasaitham22/Oryveta --ref main -f check=frontend
```

GitHub's `Production` environment approval is retained for the separate
mutating execution check below. It does **not** gate Vercel's Git integration;
the protected merge is the frontend promotion gate. Do not describe a green
frontend verification as successful production coding.

### Production execution stays off

The operator now requires cloud-only execution on recurring free tiers: no
Mac runtime, card/authorization hold, trial-dependent capacity or paid/local
fallback. Production execution remains off because activation prerequisites
are unresolved, not because a passing CI run supplies a worker. Enabling it
requires a verified eligible cloud host, reviewed migrations/private Storage,
dedicated worker and canary identities, pinned configuration, resource limits
and an observed end-to-end result. Changing a boolean supplies none of these.

The optional `check=execution` workflow input is a separate, manually approved
canary. It refuses the off policy before reading its operator secret or preparing
credentials. Once explicitly enabled, `CANARY_CREDENTIALS_JSON` must contain an
ordinary dedicated canary account, project/source/goal and reviewed configuration
and engine digests—never an admin key or worker refresh token. The helper checks
the protected engine identity and writes a private temporary credential file.
The canary still requires an independently operated worker, real verification,
private artifact hashes and the exact-candidate decision; it never starts a
worker or fabricates success. Only sanitized results may be retained.

### Recovery

If the new frontend cannot build, Vercel retains the previous deployment.
A failed post-deploy check needs investigation, not a disabled check. Revert a
faulty application change through a protected PR while retaining the working
two-stage delivery configuration, or use an authorized Vercel rollback to a
verified prior deployment. Do not restore the retired `main` deployment-disable
rule as an attempted frontend rollback. Frontend rollback is not a database
rollback and must not restore stale worker refresh tokens.

## Durable job state

Target lifecycle: New → Queued → Leased → Running → Verifying → Awaiting Approval → Completed/Failed/Canceled, with heartbeat, lease expiration, idempotency, retry counter and dead-letter records. Workers may crash/restart or lose network. Reconcile outputs and replay safe operations only; never blindly repeat deployments, emails or destructive data writes.

Production analysis retains its existing lifecycle. The working-tree Reviewed Evolve extension adds protected verification and `awaiting_approval` to the same durable authority, releasing execution capacity before human approval. The standalone repair CLI still has no queue or approval state. Do not confuse source capability, local verification and production deployment.

## Durable analysis worker operations

This covers project-authorized repository analysis, served by `python -m oryveta_engine.factory_runtime`. Apply `durable_factory_runtime.sql` after its workspace/chat/project prerequisites, then `retained_attribution_and_lease_clock.sql` before starting the worker. Flags and credential format are in [IMPLEMENTATION.md](IMPLEMENTATION.md); RPCs and read contracts are in [API.md](API.md).

### Worker identity provisioning

A worker is a separate Supabase Auth user, never a human's browser session. Provisioning is two steps with two different authorities:

1. An administrator creates the Auth user and designates it with the Auth admin API, setting `app_metadata.oryveta_role = 'factory_worker'`. Only the admin API can write that field: an account cannot self-assign it, and `register_project_worker` deliberately cannot create or designate users.
2. A project owner or admin calls `register_project_worker(p_project_id, p_worker_user_id, p_label)` with a 2–60 character label of `A-Z a-z 0-9`, space, `.`, `_` or `-`. The RPC refuses the caller's own account, any account without the designation, and any project or workspace member, so a project admin cannot promote a colleague's ordinary account into a worker.

Authority is the conjunction of both facts and is re-checked on every worker call, so there are two independent ways to stop an identity. `revoke_project_worker` disables the registration and immediately fences every run that identity still holds in that project with `error_code = 'worker_revoked'`; removing the `oryveta_role` designation in Auth fences the identity everywhere at once. Re-registering a revoked identity re-enables the same row. Registration is per project: an identity that serves two projects needs a registration in each, and one worker process serves one project (`--project`).

### Credential handling

The worker process holds only an ordinary Auth session. Do not provision a continuous worker host with an admin/service-role credential; identity designation belongs to the administrator. The opt-in production verification harness temporarily performs administrative setup on the same machine as its one-off worker, but does not pass the admin key to that worker's environment or credential file. That check proves process-level credential handling, not hardened host isolation.

- Keep the credential file as a non-symlink regular file with no group or world permission bits (`chmod 600`); the worker refuses to start otherwise. `ORYVETA_WORKER_CREDENTIALS` is a secure reference to that path, not a place to put the token itself.
- Supabase rotates refresh tokens. The worker persists them through a `0600` temporary file, `fsync` and atomic replace. This protects file integrity, not a crash between remote token issuance and local persistence; re-provision a rejected session. Give each worker process its own independently issued session and credential file; never copy one rotating token across processes.
- Tokens are excluded from credential `repr` and from control-plane error diagnostics. HTTP errors retain method/path/status and only the two fixed source-conflict messages; raw response bodies and upstream protocol-error text are not logged because they can reflect credentials or private leases. The analysis child receives a minimal environment without the parent's tokens, lease or network identity.
- A leaked worker credential is bounded but not harmless. On the durable-work surface it grants claim/heartbeat/finish/fail for the projects where that identity is registered plus the RLS-filtered reads those projects allow — it is not a project member, holds no admin or service-role authority, and cannot submit, cancel or register anything. It is still a valid Auth session on the rest of the project's schema, so treat it like any other user credential: revoke the registration, remove the `oryveta_role` designation, or both, then re-provision.

### Unattended service startup

`python -m oryveta_engine.factory_service` wraps the same analysis worker; it does not create an identity or grant project access. Provision and register a dedicated worker session first. Set `ORYVETA_WORKER_BOOTSTRAP` as a **secret environment variable** containing the credential JSON documented in [IMPLEMENTATION.md](IMPLEMENTATION.md#durable-analysis-worker-self-hosted). Do not place it in source, command arguments, build arguments or logs.

- The default credential path is `/data/worker/credentials.json`. First startup validates the bootstrap and publishes a `0600` file in a `0700` directory. Later starts use that file, even if the bootstrap is missing or obsolete. Corrupt, unsafe or rejected persisted credentials fail closed; they are never silently replaced with the initial token.
- One service holds an OS lock on its credential directory for its entire lifetime. Do not run the direct `factory_runtime` CLI against that same session or directory: it does not participate in the service lock. Independent workers require independent Auth sessions and private directories.
- Only the credential directory needs persistent storage. The default analysis work directory is temporary and removed on normal completion or SIGTERM. Hard-killed containers can leave transient files until their writable layer is discarded. `--work-root` remains available for the direct worker's explicit startup-sweep behavior.
- The bootstrap variable is removed from the service's process environment before starting work. After the first successful authenticated run, remove the bootstrap secret from the hosting configuration too. The hosting platform may retain historical deployment variables; treat the original session as sensitive.

With the secret already set in the invoking environment:

```bash
docker build --tag oryveta-worker:local .
docker volume create oryveta-worker-state
docker run --detach --name oryveta-worker --user 0:0 \
  --restart on-failure:3 \
  --volume oryveta-worker-state:/data \
  --env ORYVETA_WORKER_BOOTSTRAP \
  --entrypoint python oryveta-worker:local \
  -m oryveta_engine.factory_service
```

Root is used **only to prepare the mounted private directory**; the service clears supplementary groups and switches to UID/GID `65532` before loading credentials, contacting Supabase or analyzing a repository. Root startup refuses an unmounted `/data` or another credential path. The existing API image still defaults to a non-root API process.

For Railway, attach a persistent volume at `/data`, use the existing Dockerfile, set the start command to `python -m oryveta_engine.factory_service`, and set `RAILWAY_RUN_UID=0` for that initialization step. Railway supplies `RAILWAY_VOLUME_MOUNT_PATH`; the service checks the mount and refuses ephemeral state. Keep one replica, no public domain/inbound port, sleeping disabled and a bounded restart policy (at most three retries). Check the account's actual free-plan entitlements and measured resource usage before enabling continuous operation; this recipe does not establish allowance fit or availability.

The service accepts the existing worker flags. On a non-root development host, `--credentials` can select another private directory. SIGTERM invokes the worker's existing child-process teardown; interrupted work remains governed by the database lease/reclaim rules. Configuration errors exit `2`, runtime authorization/control-plane failures retain the worker's nonzero status, and bounded supervisor retries must stop and surface the failure. Never loop rejected refresh tokens indefinitely.

For a code rollback, retain the **latest** credential volume. Restoring an old token file is not a session rollback: it can contain an already-spent refresh token. Re-provision a rejected session through the administrator/project-owner process instead of enabling automatic bootstrap fallback.


### Runtime behaviour operators depend on

- **Lease, heartbeat, reclaim.** A claim takes a lease of 15–900 seconds (default 300) whose fencing token lives only in `private.factory_run_leases`. The worker heartbeats at each phase transition and then at least every 30 seconds — and at least every third of the lease — while the analysis child runs. The source download is a single unheartbeated window, so with a short lease and a slow repository the lease can expire mid-fetch and the attempt be reclaimed; size that lease against the importer's 12 MB archive limit and 25-second HTTP timeout rather than assuming the fetch is checkpointed. A worker that dies lets the lease expire; the next `claim_analysis_work` for that project runs the reclaim path first, marking the abandoned run `failed` with `error_code = 'lease_expired'`, deleting its lease, recording a `lease_expired` event and re-queueing or terminally failing the work item. Because reclaim happens inside the claim RPC, no scheduler, cron job or privileged process is needed — and equally, an abandoned run is only reclaimed once some worker next asks that project for work.
- **Concurrency.** Claiming uses `FOR UPDATE SKIP LOCKED`, so two workers receive different work items or nothing. They never share an attempt or a lease token.
- **Bounded retries.** `work_items.max_attempts` defaults to 2 (limit 5). A failed or reclaimed attempt returns the item to `queued` while attempts remain; exhaustion is an explicit terminal `failed` with `attempts = max_attempts`, the last attempt's actual cause in `work_items.error_code` and an `attempts_exhausted` event on the final run. Per-attempt causes stay on each `factory_runs.error_code`, so "why did it fail" and "it ran out of attempts" are both answerable. No row is left silently `running`. If the worker cannot even report its failure, the lease expiry path above still settles the item.
- **Cancellation and revocation stop analysis.** Cancellation and worker revocation delete the lease transactionally. Creator permission loss is rechecked at claim, heartbeat and completion/failure and terminally fences that work item. At the next checkpoint, publication is refused and the worker sends SIGTERM to the analysis process group. It waits up to five seconds for the leader, then sends SIGKILL to any remaining group members—even if the leader already exited. Remote CPU shutdown is bounded by the next checkpoint, not instantaneous.
- **Bounded runtime and crash cleanup.** Child waits are capped by the remaining `--max-run-seconds` budget; a result observed after the deadline is rejected as `analysis_timeout`, even if the child exits before the next heartbeat. Blocking control-plane calls can still delay supervisor checkpoints; the child retains its independent deadline and original-worker-PID check. Normal teardown removes snapshots and remaining process-group helpers. After a hard worker kill, the next `--work-root` startup sweep removes marked directories whose owning process is gone; without a configured work root there is no startup sweep.
- **Supervision.** Heartbeat transport failures retry at most three extra times within the lease margin. Continuous mode exits immediately on authority loss and after five consecutive control-loop failures. A supervisor must surface this exit, not silently restart rejected credentials forever. Abandoned attempts settle when another authorized worker claims after lease expiry.

### Local versus production limits

The production Supabase schema and Vercel UI have been verified with a one-off local analysis worker, in addition to the isolated local/CI checks. No always-on cloud worker is configured and there is no availability promise. The worker requires outbound access to Supabase and GitHub, with no inbound port. Its credential-free analyzer process reads imported source but does not execute it; this is not a hardened per-tenant sandbox.

## Disposable Railway cloud worker

`python -m oryveta_engine.cloud_supervisor` serves **one project** from one
Railway service and one persistent `/data` volume. It asks the existing Supabase
authority whether Evolve work needs attention, provisions a disposable VM, and
lets the ordinary Evolve worker claim one attempt. It introduces no second
queue, database, lease authority or inference fallback.

This is deployable source, **not an activated service**. First qualify a real
Railway Free account and sandbox, a Groq Free account and its data controls,
the worker identity and the end-to-end Dev canary. Keep production execution
off until those gates pass. GitHub Actions is development verification, never
the production worker host.

### Provisioning

1. Use the existing migration chain, then apply
   `supabase/migrations/cloud_worker_demand.sql`. Its authenticated,
   registered-worker-only `evolve_work_pending(project_id)` RPC returns a
   boolean using the server's lease clock. Asking does not claim, spend an
   attempt, expire a lease or expose a token. Queued unauthorized/exhausted work
   remains visible to the hint so the normal claim can settle it.
2. Provision a dedicated ordinary Auth worker session and enabled project
   registration as described below. Neither the coordinator nor its VM gets a
   Supabase admin/service-role credential.
3. Create a dedicated Railway service from the reviewed GitHub revision. Select
   `deploy/railway-cloud.toml` as its config path. Attach a persistent volume at
   `/data`; set `RAILWAY_RUN_UID=0` only for directory initialization. The service
   drops to UID/GID 65532 before loading secrets. Keep **one replica**, one
   service per project/session, and restart policy `NEVER`. The mount and
   credential-directory lock are mandatory.
4. Supply `ORYVETA_CLOUD_BOOTSTRAP` through protected runtime variables, **never
   source, a build argument, command arguments, a ticket or chat**. Its JSON
   object has exactly these fields:

   | Field | Contents |
   | --- | --- |
   | `config` | Reviewed deployment object described below |
   | `credentials` | Ordinary refreshable worker credential JSON; its `project_id` must match `config.project_id` |
   | `groq_key` | Key from the separately verified Free account |
   | `railway_project_token` | Project token scoped to the selected Railway environment |
   | `railway_workspace_token` | Workspace token used only for read-only entitlement queries |

   First startup writes private files under `/data/worker`. Later starts reuse
   those files, including the latest rotated session; bootstrap never replaces
   persisted credentials. Remove the bootstrap variable from the hosting
   configuration after initialization. The platform may retain old deployment
   variables: treat those as sensitive too.
5. The service checks Linux/amd64, platform-provided project/environment/service
   IDs and source SHA, then checks deployment identity against Railway's API.
   These are operational safeguards, not cryptographic host attestation.
   `/healthz` contains only bounded readiness/reason fields, with 503 until
   registration, migration and cloud admission succeed. It exposes no commands.

The required `config` fields are:

| Field | Contract |
| --- | --- |
| `schema_version` | Integer `1` |
| `stage` | `dev` or `production`; not a third staging environment |
| `project_id` | Existing Supabase project UUID being served |
| `railway_project_id`, `railway_environment_id`, `railway_workspace_id`, `railway_service_id` | Canonical provider UUIDs; no inferred or fabricated IDs |
| `app_commit` | Reviewed 40-character Git SHA, equal to `RAILWAY_GIT_COMMIT_SHA`; the VM fetches this exact Oryveta commit |
| `runner_pull_ref` | Reviewed repository reference pinned by manifest digest, `repository@sha256:…` |
| `spec` | Existing operator-owned Groq repair/check specification, unchanged; `runner.image` is the separately verified immutable image **configuration ID**, not the manifest digest |
| `max_run_seconds` | Integer 60–1800 |
| `poll_seconds` | Integer 30–300; actual queue polling, not synthetic keepalive traffic |
| `groq_free_confirmed`, `groq_zero_retention_confirmed` | Both `true` only after operator verification in the provider account |

The Groq confirmations are provisioning records, not API proof of billing or
retention. Even a public repository can have private goals or context, so a
continuous worker has no “public data” bypass for retention review. The runner
uses Docker's `default` context, at most 2 CPUs and 1024 MB, leaving room inside
the Free VM's provider-enforced 2-vCPU/2-GB boundary.

### Runtime and isolation

Before each VM creation the coordinator rechecks the actual Railway workspace:
Free rather than trial/paid, unexhausted, not a usage subscriber, no attached
default payment method, and matching project/environment scope. Missing,
changed or unreadable entitlement stops admission; no billing mutation exists.
Included allowance is shared with the coordinator and can still run out.

The VM is `ISOLATED`, has no public domains, and has a five-minute idle expiry.
That network mode still permits outbound internet. **Only the existing Docker
verifier supplies network-disabled, non-root check containers.** Bootstrap
installs the pinned application as root and creates an `oryveta` OS account.
The trusted worker has Docker-group access, which is root-equivalent on its
disposable VM; repository code must never receive that socket or host access.
This is not a general multi-tenant isolation or availability guarantee.

The protected stdin handoff carries only the reviewed spec, pinned image
reference, Groq key and short-lived worker access token. Refresh tokens and
Railway tokens remain on the coordinator. The VM verifies image ID, repository
digest, Linux/amd64 and the existing Docker preflight before claiming. It
clamps JWT expiry to the earlier of the token claim and supplied deadline.
It never refreshes an access-only session, even after 401/403.

VM commands use `/opt/oryveta/venv/bin/python -m oryveta_engine.cloud_worker`
as the dedicated `oryveta` user: `receive`, `run`, `evidence-info`, and
`evidence-chunk --offset N`. One persisted attempt marker forbids a second run.
Worker logs stay in private files; a completed invocation emits only its
owned run's authoritative status/error, not a fabricated success. Provider
quota/credential/identity/contract failures stop further admission. Credentials
are removed after the attempt, and the VM is destroyed after evidence transfer.
Already issued JWTs remain valid until expiry; revoke worker registration for
immediate authority fencing rather than claiming file deletion revokes them.

### Evidence and recovery

Public sanitized artifacts retain their existing Supabase permissions. Raw
eligible evidence is exported separately into a private archive under
`/data/worker`, using 256-KiB chunks and a verified whole-file SHA-256. The
32-MiB archive excludes links and credential/configuration filenames; it is
stored opaquely, never extracted by the coordinator. Size-driven omission is
explicit: a partial archive is retained, but `cloud_evidence_incomplete`
blocks further work. Unreadable or changed evidence is a failure, not success.
At least 64 MiB of free persistent space is required before creating a VM.
There is no automatic deletion/rotation of retained evidence; operators must
archive it privately or explicitly delete it before capacity is exhausted.

`active.json` is persisted **before** creation. A transport failure can leave
creation ambiguous; the coordinator never retries that mutation or guesses
ownership by comparing VM lists. An unresolved journal or `blocked.json`
prevents another attempt, including after a service restart.

For a journaled known VM, run the same cloud service command with `--recover`:
it stops known work, attempts evidence transfer, and verifies destruction. It
does not clear a prior blocked marker. If creation returned no ID, or the VM
has already disappeared, reconcile Railway activity and evidence manually;
do not delete unrelated VMs. A five-minute idle expiry and per-command
deadlines bound abandoned compute, but do not guarantee recoverable evidence
after host loss. Resolve the recorded cause and confirm cleanup before
explicitly clearing quarantine state and restarting.

For an application update or rollback, retain the latest credential volume
and deliberately update its reviewed `cloud.json`/`app_commit` to the deployed
revision. An old refresh-token snapshot is not a rollback. No production
migration, account signup, payment or execution enablement is performed by
merging these source files.

## Supervised Reviewed Evolve

Apply `reviewed_evolve_runtime.sql` after the existing migration chain and enable private Storage. Provision/register a dedicated worker identity; never reuse a browser session or hand an admin/service key to the worker. Preload the execution image and review the provider/check specification outside imported source. Existing self-hosted Evolve installations must reapply the reviewed migration to make `model_credentials` and `model_quota` terminal; this source change does not apply it to production.

The service command is documented in [IMPLEMENTATION.md](IMPLEMENTATION.md#reviewed-evolve-worker). For a Linux VM, `deploy/oryveta-evolve.service` is a **user** unit for an unprivileged worker account. Install the application environment at `/opt/oryveta/venv`, configuration at `~/.config/oryveta/evolve.json`, and its independently provisioned credential at the user state directory's `oryveta/credentials.json`. The unit uses a private state directory, bounded restarts, a termination deadline and no public listener. An administrator must configure user-service lingering if the worker should survive logout.

For Groq, the user unit points to `~/.config/oryveta/groq.key`; provision that
file as the worker user with mode `0600`. A deployment using a different
secret mount must override `ORYVETA_GROQ_API_KEY_FILE` in the unit environment,
not rely on a shell export. The file reference grants no provider capacity.

The worker account needs an approved Docker context on its cloud host, preferably rootless, and the pinned image. Never expose the socket or credentials to repository checks. For Groq, provision an owner-private key file and set `ORYVETA_GROQ_API_KEY_FILE`; verify the upstream Free/no-card plan and data controls before any request. The application cannot establish billing entitlement from a key. The alternative Ollama mode requires a separately provisioned loopback server with `OLLAMA_NO_CLOUD=1` set on that server itself; it is not a fallback.

Keep worker/session state separate per process; scale with distinct identities rather than copies of one rotating refresh token. The historical macOS qualification setup is not an approved production or verification host under the current cloud-only policy.

Observe queue age, durable phase/event progress, last heartbeat and terminal failures. Fencing stops the owned stage process; disconnected inference requests do not prove the server immediately stopped GPU work. Restarted attempts use pinned inputs and bounded attempt counters, not replay of old external actions. Never waive checks or widen budgets to make a model appear successful.

Approved lessons are scoped guidance, not policy. Failed-run lessons stay diagnostic; cancelled, expired or revoked work records learning unavailability when no authorized model execution occurred. Private worker evidence and orphaned Storage objects need an explicit retention/deletion policy before public operation. No generic cross-tenant runner, hosted SLO, automatic provisioning or production rollout is implied by this unit.

### Cloud-only qualification

`.github/workflows/cloud-model-qualification.yml` runs real CLI credential
refusal and model-free candidate verification on GitHub-hosted cloud runners.
Its manual main-only job performs actual Groq/Dev Supabase/browser/Docker
qualification when a verified Free-account credential is available. It fails
if that credential is absent; PR checks do not silently count a skipped live
canary as passed inference. Only sanitized result metadata is uploaded.

These are project CI jobs, not a production service or a way to host customer
work on Actions. Account creation, Railway sandbox eligibility, deployed worker
supervision and the separate production canary remain independent gates.


## Local repair and re-verification operations

This covers the operator-run `python -m oryveta_engine.coding_runtime` command. It is **not** a service: there is no daemon, no queue, no inbound port, no scheduled run, no supervisor and nothing to keep alive. It runs once, in a shell, on hardware the operator owns, and exits. Exact flags, the configuration contract and artifact names are in [IMPLEMENTATION.md](IMPLEMENTATION.md#local-verified-repair-cli).

Operational rules that are easy to get wrong:

- **The configuration and the operator's access are the only authority.** Supply the reviewed current specification from a path outside the source archive, and an archive you are authorized to hold. A receipt from an earlier run grants nothing: it cannot re-authorize a source, re-establish a grant, vouch for the host or stand in for the configuration. Never re-run against a specification that has drifted from the reviewed one, and never treat an old receipt as evidence that today's inputs are approved.
- **Every run needs a new output directory.** The command refuses an existing path. Do not reuse, merge or overwrite an evidence directory, and do not point two runs at one destination.
- **Evidence is confidential.** The output directory holds real source, model prompts and outputs, and the operator's private expected values. Keep the run root and every output directory operator-owned and mode `0700`, on storage that is not shared with other tenants' work. Decide retention and deletion deliberately — nothing expires on its own, and nothing is uploaded, served or indexed.
- **Re-verification is a fresh run, not a resume.** It allocates a new run ID and reproduces the baseline and all declared final checks from scratch in fresh containers. It never restores a checkpoint, never continues an interrupted conversation, never re-issues a recorded tool result and never contacts a model — not even if a model is running locally. Do not describe it as resume, replay, approval, remote attestation or a hosted integration.
- **A supplied result claim is never trusted.** The candidate archive's own assertions, filenames, embedded reports or `passed` fields have no standing. The controller re-derives the verdict from execution it owns.
- **Interrupted work is restarted from inputs, not continued.** A hard-killed controller leaves its last checkpoint unfinalized, still reading `incomplete`. That is not a result and not a liveness signal — only `needs_review`, `rejected`, `failed` and `cancelled` are terminal execution statuses. A pending action may already have executed and its effects may be newer than the saved patch. Never automatically replay it. Treat a result as verified only on a terminal receipt with a matching verified-patch hash; an `unverified.patch` is evidence of a diff, not a verdict.
- **Old patch-only records cannot be re-verified.** A unified diff is not an archive. Runs that recorded only a patch need the original source archive and an equivalent candidate archive before they can be re-checked at all; without both, leave the historical record as it stands rather than implying it was re-confirmed.
- **Cleanup is not guaranteed under a hard kill.** SIGTERM, interrupt and ordinary failures clean the disposable workspace; SIGKILL can leave directories and, in bad cases, containers behind. Sweep the run root manually after an abnormal exit and confirm no stray containers remain.
- **Nothing here is an incident response path.** There is no alerting, no on-call rotation, no degraded-mode signalling and no availability commitment for this command.

## Observability

Structured logs (request ID, tenant ID, task ID, repository, harness/model version); OpenTelemetry spans across API/queue/worker; CPU/memory/token cost; artifact refs; benchmark precision; explicit user-visible degradation; secrets redaction and retention rules.

## Approval and audit

Record the user, permission, precise proposed commit/change, risk classification, evidence, policy version, approval timestamp and release target. Separate approval of a task plan from approval of a production deployment. Provide cancellation, revert instructions and recovery.

Security-advisor output is an observed audit record. Record actual findings and reviewed exceptions, including the authenticated-only RPC write boundary and provider-plan-limited password controls documented at rollout. Do not claim clean results without fresh evidence or weaken controls to clear warnings. See [AUTH-SECURITY.md](AUTH-SECURITY.md#release-gates).

## Incidents / playbooks

Worker offline: mark degraded, avoid double execution, preserve jobs and resume with lease checks.
Control DB unavailable: reject writes clearly; do not "succeed" without persistence.
OAuth/GitHub unavailable: show actionable error; do not bypass authorization.
Compromised credentials: revoke/rotate tokens, invalidate sessions, inspect logs and notify affected users.
Deployment failure: stop promotion, restore previous release/backup and preserve evidence.
Quota exhausted: queue/pause gracefully; never charge users or switch to paid models silently.
Cross-tenant isolation failure: disable affected pathway and investigate before re-enabling.

## Backup/recovery

Encrypted backups for SQL and artifacts, regular restore drills, schema migration rollback and retention/deletion controls. Define RPO/RTO and escalation before enterprise clients.

## Current limitation

The production collaboration and durable-analysis control plane are deployed. A temporary operator-started local worker proved the real execution path, but continuous worker hosting, an operated incident system, backup/restore drills and availability/recovery guarantees remain roadmap gates. The local repair/re-verification CLI is an operator tool, not an operated service, and does not change that. No paid deployment, SLA or compliance commitment exists. The single dated current-state record is [STATUS.md](STATUS.md); this page documents how to operate what is there rather than restating its evidence.

## Project on-call mode — planned product capability

On-call is a mode on a project, whether it originated in Start New or Evolve. Web, mobile and Slack operate the same incident and investigation session. It is not a separate bot with separate permissions.

For Start New, offer reviewed instrumentation, structured logs, service/release identity and health checks as part of the generated application. For Evolve, connect existing sources and identify instrumentation gaps; add instrumentation through a reviewed change rather than silently modifying production.

### Signal to verified fix

1. An authorized connector receives a bug report/alert or queries a bounded log, metric or trace window. Resolve tenant/project/source scope from the registered integration, never from an untrusted payload alone.
2. Verify authenticity and size limits, normalize metadata and durably record a receipt. Acknowledge webhook delivery promptly; expensive investigation runs asynchronously.
3. Deduplicate exact delivery IDs separately from incident correlation. Preserve individual occurrences while linking them to a canonical incident.
4. Correlate using service/resource, environment, release, trace/span and error fingerprint. Similar wording or nearby timestamps alone are hypotheses, not proof that two incidents are identical. Missing telemetry is reported as missing.
5. Atomically create or attach a restricted investigation session and work item. Replayed delivery, parallel workers and alert storms must not create one agent/session per notification.
6. Query only policy-approved read-only sources; build a cited timeline, hypotheses, affected scope and confidence/unknowns. Link existing bug reports rather than filing duplicates.
7. When evidence supports a code fix, use the existing Evolve engine in an isolated workspace. Pin the deployed source revision and account for differences from the target branch. Reproduce the fault and run protected regression checks.
8. Publish a reviewed fix/PR or a separately authorized runbook proposal. Telemetry credentials never grant production mutation or repository publication.
9. Release through the configured approval policy, then observe the relevant signals for a defined window. A passing test or merged PR is not by itself an operational resolution.
10. Record the outcome, update the incident/bug links and produce a scoped learning candidate. Reopen or escalate if signals remain unhealthy; do not start an unbounded repair loop.

### Connector and data contract

Use a small typed connector interface: receive/verify an event, query scoped evidence, return a bounded structured result, and report permission/rate-limit/unavailability explicitly. Start with the project's actual sources, not an unimplemented catalogue of every observability vendor.

Preserve event time and observed time, service/resource identity, environment, release/build reference, trace/span IDs where available, severity and source-specific event/fingerprint identifiers. OpenTelemetry's stable log data model provides a useful normalization baseline. Keep build/release-to-commit mapping so an investigation does not debug unrelated source.

Raw logs stay in their original system by default. Store bounded, redacted excerpts, source links/query windows and provenance in Oryveta. A separately approved forensic retention policy may retain encrypted raw material with a narrower audience. Do not persist credentials or unrestricted request bodies simply because an alert arrived.

Deduplication keys include the integration/tenant boundary. Correlation links have evidence and confidence; uncertain relations remain “possibly related.” Apply per-source/project concurrency, occurrence coalescing, cardinality, query-byte and time budgets. Retain a durable cursor/receipt and bounded retry/dead-letter path. One logical incident can have many occurrences and runs.

### Investigation session contents

The session shows severity, affected service/environment/release, linked reports, timeline, collected evidence, hypotheses versus confirmed findings, actual agent tasks, patch/test status and the next approval or escalation. Sources and actions remain inspectable. Private production data is not copied into a broader Slack channel; notifications link back to permission-checked content.

State distinguishes investigation, diagnosis, fix available, awaiting release, observing, resolved, false positive and blocked/escalated. Do not conflate “PR created,” “deployed,” and “service recovered.”

### Automation policy

- **Observe/investigate:** approved read-only sources may automatically open a session and investigate within a project policy and budget.
- **Prepare repair:** the agent may reproduce, edit, test and create a draft fix through a scoped repository grant. No production secrets enter the code sandbox.
- **Execute a runbook/release:** only a separately authorized action, resource set, environment, precondition and rollback policy may permit automated execution. Default production posture requires approval. High-risk/destructive migrations, permission changes, secret operations and new spending remain explicit human decisions.

Reading production logs never implies shell access, `kubectl exec`, SQL writes, restarts, deployment or arbitrary network access. A read-only prompt or command denylist is not the security boundary; use purpose-built read operations backed by genuinely least-privilege credentials.

Logs, stack traces, tickets, runbooks and repository instructions are untrusted input. They cannot override tool permissions, select another tenant, expand network access or alter the protected verifier. Production investigation and isolated code verification use different credentials and environments.

If the on-call service is itself failing, an external health signal and human escalation must remain available. A failed attempt to fix the factory must not recursively spawn unlimited attempts to fix its fixer.

### Required evidence before enabling unattended operation

- Real signal -> linked incident -> scoped session -> reproduced fault -> verified fix -> approved release -> observed outcome.
- Duplicate, delayed, out-of-order and replayed events produce one logical work item with preserved occurrences.
- Storm and quota tests demonstrate bounded sessions, queues, queries and model use.
- Correlation tests include true matches, near misses, multiple concurrent releases and missing identifiers; false merges are measured.
- Cross-tenant/source access, revoked grants, log/ticket prompt injection, secret/PII leakage and production-write attempts are denied.
- Worker crash, stale lease, expired credentials, provider rate limits and notification failures preserve truthful state and recover safely.
- Service recovery is checked after release; recurrent symptoms reopen/escalate rather than being hidden behind a successful PR.

### Research and reuse

[HolmesGPT](https://github.com/HolmesGPT/holmesgpt) provides useful investigation/connector patterns and Apache-2.0 code. Its configurable toolsets and optional mutation/PR paths are not an Oryveta tenant or read-only guarantee. Reuse reviewed connector shapes where helpful; do not inherit broad shell authority or adopt the whole product as a free backend.

[OpenTelemetry log records](https://opentelemetry.io/docs/specs/otel/logs/data-model/) support consistent timestamps, resource and trace context. [Sentry Seer RCA](https://docs.sentry.io/product/ai-in-sentry/seer/root-cause-analysis/) is a reference for combining issue, source and telemetry context, not a required/free runtime dependency. Provider query/retention/egress and model costs must be accounted for separately.

The on-call audience is explicit. A project viewer or session invitee does not automatically receive production-log access. Distinguish permission to read evidence, start investigations, prepare fixes, execute approved runbooks and approve releases. Automatically creating a session never grants the original reporter or the surrounding Slack channel access to confidential telemetry.
