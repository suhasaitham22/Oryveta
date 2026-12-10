# Oryveta implementation status

## Current capability and release map

**Current boundary:** Reviewed Evolve and opt-in Groq inference exist in source, while production execution remains off pending eligible cloud accounts, a deployed worker and a passing canary. The current operating policy is free-cloud-only: no Mac runtime, no card or hold, no trial-dependent hosting and no paid/local fallback. Dated evidence below distinguishes source, cloud CI, earlier local qualification, preview and production; none establishes an availability guarantee.

| Surface | Implemented boundary | Not implied |
| --- | --- | --- |
| Hosted collaboration | Supabase sign-in, saved projects/briefs, roles/invitations and separately shared private conversations; production authorization evidence is recorded below | Hosted coding or a general availability SLA |
| Durable analysis | Deployed work/run/event/lease authority; production analysis exercised with an operator-run one-off worker | A continuously hosted worker |
| Public design and pricing | Evidence-led Home, Pricing, labelled synthetic example downloads and a free-preview entry, verified in the review preview | Billing, customer traction, YC affiliation or a commercial launch |
| Local FastAPI/SQLite engine | Separate identity, deterministic starters and bounded read-only source analysis | A bridge that forwards hosted sessions into local tools |
| Local coding CLI | Model-driven scoped repair, interruption checkpoints and private candidate export; model-free re-verification of an explicitly supplied candidate | Resume/replay, automatic approval, GitHub publication, remote attestation or multi-tenant production isolation |
| Reviewed Evolve | Source implementation with durable project work, typed roles, explicit provider selection, protected checks, private artifacts, exact-candidate human decisions and scoped lessons | Operated cloud hosting, successful live Groq inference, private GitHub App publication or automatic deployment |
| Dev → Production delivery | Isolated Dev integration and guest PR previews; protected-main Git deployment using a reviewed public production profile and read-only post-deploy verification | A permanently hosted Dev database, unlimited free capacity, or enabled production execution |

The goal is verifiable maintenance changes for small teams first, then the broader Start New/Evolve factory. Community software is $0; hosted preview capacity and proposed Team pricing remain governed by [PRICING.md](PRICING.md). Consented real-repository outcomes, repeat use, review effort and willingness to pay—not additional website polish—are the next qualification evidence.

## Disposable cloud worker implementation — 2026-12-10

[PR #62](https://github.com/suhasaitham22/Oryveta/pull/62) adds the Railway
coordinator and disposable VM entrypoint around the existing Groq/Evolve
implementation. The source keeps Supabase as the work authority, transfers
access-only worker sessions, verifies Free entitlement before VM creation,
and fences uncertain creation/cleanup or incomplete evidence. The
[runbook](OPERATIONS.md#disposable-railway-cloud-worker) includes provisioning,
credential rotation, resource bounds and explicit recovery.

At candidate `d99b643`, the
[cloud bootstrap smoke](https://github.com/suhasaitham22/Oryveta/actions/runs/48654663920)
passed on GitHub-hosted Ubuntu: real root provisioning and unprivileged
entrypoint, refusal of an uninitialized/malformed handoff, real pinned-image
Docker preflight, and private access-only credential materialization. The
coordinator CLI also refused a host without Railway deployment identity.
Synthetic credentials exercised handoff only; no Auth or Groq inference was
claimed from that smoke. The existing credential-free repair/reverification
smoke passed too.

[Real Supabase/browser integration](https://github.com/suhasaitham22/Oryveta/actions/runs/48654663821)
passed with the new demand RPC and transactional authorization/lease-clock
regressions. The first Python matrix found a wrapped-stream private-log
capture bug and two fixture errors; the capture now redirects both Python
streams and child process file descriptors. Current full-suite results are
attached to the PR rather than inferred from the bootstrap pass.

At `053e21d`, the [full cloud matrix](https://github.com/suhasaitham22/Oryveta/actions/runs/48655961006)
passed Python 3.11–3.13; Python 3.12 reported **1,353 passed** and **86.62%**
branch-inclusive coverage against the unchanged 84% gate. The
[expanded VM smoke](https://github.com/suhasaitham22/Oryveta/actions/runs/48655961108)
also exercised private Python/child-process output capture and a complete,
hash-verified CLI evidence export. These results still do not constitute
live Railway API or Groq inference qualification.

The final API-contract check also reproduced a human-approval/readback race
in [cloud CI](https://github.com/suhasaitham22/Oryveta/actions/runs/48656922053):
an owner can approve before the VM reads its final run row. The coordinator
now accepts Supabase's actual `succeeded` state rather than the nonexistent
`completed` state; the regression remains in the suite.

**Activation remains blocked:** no Railway/Groq account credential handoff,
live provider qualification, deployed continuous worker or production Evolve
schema rollout was performed. The production execution-off profile remains
unchanged. The public website, Supabase collaboration and Git delivery remain
separate from this unactivated execution service.

## Cloud inference implementation and cloud-CI proof — 2026-12-10

[PR #61](https://github.com/suhasaitham22/Oryveta/pull/61) adds real Groq HTTP
inference to the existing repair and Reviewed Evolve paths. It supports native
tool turns and separately schema-constrained roles/reviews, a fixed provider
origin, an explicit GPT-OSS model allowlist, private key-file handling and no
fallback. Hosted provenance records the provider/model selection rather than
pretending a remote weights checksum exists. Re-verification remains
model-free and credential-free.

The [cloud CLI smoke](https://github.com/suhasaitham22/Oryveta/actions/runs/48632303834)
passed on a GitHub-hosted Ubuntu runner at candidate `1d8518d`:

- A Groq repair request with no credential failed explicitly with
  `model_credentials` and exported no candidate.
- A Groq-configured model-free re-verification ran the seven protected checks
  in real Linux containers, returned `needs_review`, recorded **zero model
  calls/tokens**, and refused an out-of-scope candidate with `candidate_scope`.
- This was real CLI/container execution, **not** a live Groq response or an
  enabled production factory. No model, database, sandbox, build or test was
  executed on the Mac for this change.

The first full cloud test matrix exposed two stale CLI test-construction seams
after the provider-factory cutover; those were migrated without weakening the
interruption or verification assertions. At candidate `af19577`, the
[cloud CI matrix](https://github.com/suhasaitham22/Oryveta/actions/runs/48634107174)
passed Python 3.11, 3.12 and 3.13; the Python 3.12 run reported **1,205 passed**
and **88.07% branch-inclusive coverage** against the unchanged 84% floor.
[Real Supabase/browser integration](https://github.com/suhasaitham22/Oryveta/actions/runs/48634107144)
and the [cloud CLI safety smoke](https://github.com/suhasaitham22/Oryveta/actions/runs/48634107394)
also passed. These are source/contract checks, not live-provider inference.
Source review also corrected translated-message token reservations and made
provider credential/quota failures terminal in the re-applicable Evolve SQL
migration; the new SQL regression checks actual queue transitions.

The manual cloud Evolve canary requires a separately verified Free Groq
credential. Its skipped state on ordinary PR checks is **not** successful
inference. The latest bounded headless enrollment attempt for Railway and Groq
still reached GitHub sign-in, with no account/key handoff. Provider credentials,
actual Free-plan eligibility, Railway sandbox isolation, production schema and
worker registration remain activation gates. No production migration, worker
provisioning or execution enablement was performed by this source change.

Earlier local results below are historical evidence only. The assistant-managed
Mac model service, readiness API/worker and dedicated sandbox VM have been
stopped; they are not a fallback for missing cloud capacity.

## No-new-provider-spend AI qualification — 2026-12-08

**Result:** genuine local inference and sandbox execution passed; this is not
a trial-credit integration, a fake model or a production execution rollout.
Executable source was the merged two-stage revision
`8dc769f423ae4b9aed4e2483db44f555429c9a99`. The existing adapter, checks,
authorization and production execution-off policy were not weakened.
[Provider terms and selection](INFRASTRUCTURE.md#non-trial-free-options-checked--2026-12-08)
and the [Mistral repair recipe](MODEL-GATEWAY.md#no-api-fee-mistral-repair)
keep license cost, service quotas and host availability separate.

### Observed local results

- Downloaded the real Apache-2.0 `ministral-3:3b` weights: **2,953,840,808 bytes**,
  Q4_K_M, digest
  `f04aa1c738f64e13c625b82ae92504fc0260fa6723b509ed1ece0fa188179b1d`.
  Ollama 0.40.8 advertised native tools, completion and vision; the local
  adapter verified the installed non-cloud model identity.
- The unchanged numeric-version repair smoke passed **all seven checks**:
  five model turns, four tool calls and 6,130 observed tokens. Its actual
  exported candidate then passed independent re-verification in new containers
  with **zero model calls and zero inference tokens**. No candidate was
  published to a repository.
- **Mistral did not pass the larger Evolve qualification.** Requirements and
  planning passed, but implementation returned `model_unavailable`; no
  successful candidate or approval was claimed. Private failure evidence was
  retained. A small repair pass is not general agent-quality evidence.
- Separately selected the already-installed Apache-2.0 `qwen3-coder:30b`,
  digest `06c1097efce0431c2045fe7b2e5108366e43bee1b4603a7aded8f21689e90bca`.
  The real browser/worker/Supabase/Ollama/Docker journey passed all **seven
  stages and eight protected checks** against the operator-defined Click
  memoryview extension, including baseline reproduction and preservation.
  This was not a claim of an upstream Click bug or a general coding benchmark.
- The browser submitted work, closed, reconnected, downloaded the candidate
  and patch with byte/hash verification, displayed at 390px and 320px without
  horizontal overflow, and approved the exact candidate. Duplicate submission,
  cross-tenant artifact access, stale/unauthorized approval, cancellation of
  late completion and revoked-worker admission were exercised. Five proposed
  lessons passed the approval/activation lifecycle. This run did **not**
  exercise the optional crash/restart mode.
- Successful Dev run: `60dccfee-4a2a-45be-951a-aa5eb442095a`; Click source:
  `08b803cf32ceb2ae6a772c62d5da42757a897d44`; candidate:
  `2e2133d0210a50dfda91aa8364939b05f67de2ec0fd2dcc3ff058df846adc5b5`.
- **13 real Docker isolation tests passed** on the existing Linux/arm64 Colima
  host and pinned Python image
  `sha256:b18b261e1b4974b4f321451ad5251ded85abb22c2b8b262da527dda1d031ab30`.
  Checks covered network denial, host/root write denial, secret/socket absence,
  resource bounds and watchdog/controller-loss cleanup. Initial operator
  attempts correctly refused an unshared run directory and, separately, a
  missing Docker configuration; selecting the existing approved mount/context
  resolved them. No whole-home VM share, privileged runner or host fallback
  was introduced.
- Six schema/migration files and five SQL authorization suites passed on a
  fresh **local native Supabase** stack. No new hosted database or production
  migration was used. Inference ran natively on the Mac; generated code ran
  inside the restricted containers. These are distinct trust boundaries.

### Hosted state and remaining prerequisites

Read-only management confirmed Oryveta's Supabase organization on **Free** and
its existing production project `ACTIVE_HEALTHY`. The account already has two
active projects; no unrelated project was deleted or paused to free a slot.
Dev continues to use local/CI data, not production records or paid branching.

All four merged-main workflows passed at the source revision above: CI,
React/auth browser QA, legacy browser smoke and production verification.
The production verifier also passed locally: exact commit/backend binding,
five public routes with exact-origin CSP, six reserved paths absent, email
and GitHub sign-in configured, and `execution_enabled=false`. This was
read-only frontend verification, not an OAuth consent or coding canary.

Cloudflare's saved authorization was expired and could not refresh;
Wrangler 4.172.0 under Node 24 could not authenticate. The Vercel CLI also
reported logged out. Git-driven frontend deployment still works, but does
not supply those administrative/API credentials. No hosted inference,
provider plan upgrade, sandbox subscription or remote adapter was activated.

Continuous production execution still needs an approved available host,
dedicated worker/canary identities, reviewed schema and private Storage,
pinned configuration and explicit enablement. Remote-provider integration
would additionally need renewed authentication, verified free entitlement
and its own end-to-end qualification; changing the local-only endpoint
allowlist is not a safe substitute. The operator's hardware, power, disk,
backups and uptime are not free services or guaranteed for life.

## Free Dev → Production delivery — 2026-12-07

The operator requested exactly two logical stages and selected keeping
production execution off. The previous QA/pre-production chain, extra managed
project references and CLI-token promotion are retired rather than retained as
aliases. No new paid service, domain, managed database or worker is required
for this frontend delivery path.

Dev uses isolated local/CI Supabase and real integration tests. Vercel PR
previews are its guest planning surface by default, not a shared hosted Dev
database. Production reuses the existing Vercel Git integration and Supabase
project. A protected-main production Git build must match the repository,
branch and commit before it can load the reviewed public profile. Dev never
loads that profile or borrows production data.

The public release manifest is now v2 and includes `execution_enabled`, a
declared policy rather than a worker-health signal. Production's profile sets
it to false; runtime panels do not mount or request run history, while sign-in,
projects, memberships, private conversations and local-engine use remain
available. No production schema change or worker/model startup was performed.

Exercised local evidence:

- **1,112 Python tests passed; 87.79% branch-inclusive coverage**, with real
  Docker cases enabled against the approved pinned image/context and the
  unchanged 84% floor. Ruff, Bandit and actionlint passed.
- Nine storyboard contracts, 46 public-configuration boundaries, seven shipped
  execution states, 16 profile refusals, five deployment targets and 15
  production Git-admission refusals passed. Both Dev build targets passed.
- The production Git entrypoint built the production-bound bundle with
  execution off and credential-free v2 metadata under synthetic Git test
  metadata. This rehearsal is not a claim of a deployed source commit.
- Real desktop/tablet/mobile guest and self-hosted browser flows passed,
  including no implicit hosted Supabase traffic and preserved local ZIP
  analysis/cancellation behavior.
- Six schema/migration files and five SQL authorization suites passed on the
  isolated Dev stack. Real email/PKCE, projects, role denial, private
  conversations, revocation and desktop/mobile collaboration passed with
  execution explicitly off and **zero runtime-table/submission requests**.
- An enabled Dev canary submitted from the real browser, closed it, completed
  analysis through an independently started worker, reopened the UI and
  verified the persisted download. Its loopback backend and synthetic
  development commit were not production resources.
- The production execution credential helper refused the off policy before
  reading a canary secret or creating a credential file. Verifier regressions
  also caught and corrected two false-positive paths: retrying a malformed
  manifest that already names the expected commit, and accepting a provider
  that the current sign-in UI does not support.

Protected merge is frontend release approval. `release.yml` performs bounded
read-only verification after the existing Git integration deploys `main`;
it does not provision compute, change provider plans or claim execution
readiness. Production's separate manual execution canary still needs explicit
enablement, an approved host and its own approval/credentials. Current
deployment evidence is attached to the exact GitHub revision and review.

## Earlier four-stage delivery (retired) — 2026-12-07

This is a historical record. Its managed-stage activation requirements and
deployment-disable rule are superseded by the two-stage path above.

The source candidate adds explicit `dev`, `preview`, `qa`, `preprod` and
`production` build identities, removes implicit production Supabase clients
from React and legacy local pages, and publishes credential-free release
metadata. QA/pre-prod/production require configured, distinct backends and a
source commit. The release workflow admits only the tested protected-main
revision, requires a real analysis canary in QA and a real Reviewed Evolve
canary in pre-prod/production, and promotes a staged production frontend only
after the canary passes. [Configuration and operating contract](OPERATIONS.md#staged-frontend-release).

Applied and read back on GitHub: `main` now requires PRs, up-to-date branches,
conversation resolution and nine GitHub Actions checks, enforced for admins;
force pushes and deletion are disabled. QA/pre-prod/Production are restricted
to protected branches. Production requires the repository owner's manual
approval and disables admin bypass. There is only one configured maintainer:
independent PR approval is **not** enforced, and the owner can approve their
own release. This is not a claim of independent human review.

Exercised local evidence:

- Both browser targets, nine storyboard contracts and 32 public-configuration
  boundaries passed. Real desktop/tablet/mobile guest and self-hosted flows
  passed, including release metadata and zero implicit hosted Supabase
  requests. Legacy preview/onboarding/navigation checks passed after removing
  their obsolete expectation that cloud email login is enabled by default.
- Six schema/migration files and five SQL authorization suites passed on an
  isolated native Supabase stack. Real email/PKCE, project grants, private
  conversations, revocation and desktop/mobile configured-auth flows passed.
- The new stage canary completed real browser-submitted analysis through an
  independently started worker and verified the downloaded persisted result.
- The Reviewed Evolve canary completed all seven stages and eight protected
  checks on a disposable public Click snapshot, downloaded/hash-checked all
  four private artifacts, and approved the exact candidate through the
  browser. The model-free verification recorded zero model calls/tokens.
  Run: `3d2ee6f9-6a9a-4814-ad01-83a7bcadfe6a`; source commit:
  `08b803cf32ceb2ae6a772c62d5da42757a897d44`. This is the operator-defined
  memoryview contract, not an upstream bug fix or a model-quality benchmark.
- A separate project had an enabled registration but no running worker.
  Its real canary failed with `no_worker` at the bounded deadline and
  cancelled only its own work item; the cancelled state was read back from
  PostgreSQL through the normal user's API.
- Actual frontend packaging checked release identity and emitted scoped
  Vercel Build Output API configuration. The pinned Vercel CLI was installed
  and exercised, but its prebuilt dry run refused missing login credentials.
  No authenticated CLI deployment or promotion is claimed from that check.
- **1,039 Python tests passed**, with **87.79% branch-inclusive coverage**
  against the unchanged 84% gate. Real Docker cases used the explicit pinned
  Linux/arm64 image and approved local context. Ruff, Bandit, compilation and
  actionlint passed; workflow lint also exposed and corrected an ineffective
  negated shell audit guard without suppressing a security check.
- The actual Vercel preview for `c8f8922b9ee719145094bbe32d2a429f07773fd0`
  passed desktop/mobile navigation, downloads, guest workflows and zero
  Supabase requests. Its public manifest reported `preview`, the exact
  commit and `auth_configured: false`; this was not a QA backend deployment.

**Initial remote preflight was blocked.** Pushes did not start Actions, so the same
CI, React/auth and legacy-browser workflows were explicitly dispatched.
The first React/auth attempt and the legacy-browser run ended with
`startup_failure`, with no jobs or test logs. GitHub's annotation reported
an internal unexpected error, request ID
`16a6ad3b-f273-11f1-835b-6c1277bdead6`. After one React/auth retry, both it and
CI remained queued with zero jobs during the bounded observation.
Runs: [CI](https://github.com/suhasaitham22/Oryveta/actions/runs/47899909792),
[React/auth](https://github.com/suhasaitham22/Oryveta/actions/runs/47899910019),
[legacy browser](https://github.com/suhasaitham22/Oryveta/actions/runs/47899909835).
No failing application test was reported by those initial runs, and they were
not counted as passed verification.

**Recovery:** the complete preflight subsequently passed at
`c68efe65e20ea189af9f96eefd56c6c173e819d0`:
[CI / Python 3.11–3.13 / security / Docker](https://github.com/suhasaitham22/Oryveta/actions/runs/47902799172),
[React and real Supabase integration](https://github.com/suhasaitham22/Oryveta/actions/runs/47902800135),
and [legacy browser](https://github.com/suhasaitham22/Oryveta/actions/runs/47902799486).
PR #57 was then merged to main at `144ec284ab09ddcbbcde0d77d20b14c09f7b6565`;
its main-branch checks also passed. The staged branch incorporates that merged
main. Required checks still apply to the final PR head; this recovery does not
provision hosted stage resources or waive the activation prerequisites below.

All local canary sites used an explicit synthetic development commit identity,
not a claim that an uncommitted build was a released Git revision. Raw source,
operator configuration and traces remain private. The disposable local backend
and its canary/worker credential files were removed after verification.

**Cloud activation remains blocked:** no new paid resources were authorized,
no hosted QA/pre-prod projects or canary/worker sessions were provisioned,
and Vercel CLI deployment credentials are absent. Known public production
configuration was recorded in its GitHub environment, not copied into
non-production. Production migrations, worker/model hosting and a live
staged-release execution were not performed. The source disables automatic
Git deployment from `main` once merged; merging is therefore a deliberate
cutover to the gated path, not permission to skip missing prerequisites.

## Readiness assessment and local recovery — 2026-12-06

GitHub `main` at `f37d29fdcaa02f7c88dab6bb0c828c33fee5e5f5` passed
CI, React Studio browser QA, legacy browser smoke and static preview checks.
Vercel reported a successful production deployment of that same commit.
GitHub reported `main` as unprotected; green checks do not enforce review.
The three open dependency PRs (#44, #52 and #55) were not merged by this assessment.

The local API, separate SQLite worker and loopback-only Ollama service were
started with isolated application data. No production database migration,
worker registration, paid capacity or hosted execution rollout was performed.

Exercised evidence:

- Both Studio builds and the nine storyboard contracts passed. Real Chromium
  passed hosted-style and self-hosted desktop/tablet/mobile navigation, exports,
  cancellation and reduced-motion flows; the optional spatial renderer also
  passed its actual canvas interaction check.
- Real HTTP requests created and exported a Python starter, imported a ZIP,
  and observed the separate worker complete analysis with the expected syntax
  finding. These flows use local identity, not hosted Supabase sessions.
- The real Qwen3 8B text-generation smoke initially failed with an empty answer.
  The text-only gateway now requests `think: false` and rejects empty/whitespace
  output instead of returning successful blank text. The unchanged 32-token
  smoke then passed; a real browser request returned the correct answer to
  `2 + 2` with two observed output tokens and no page errors. Budgets and
  conservative failure accounting were not relaxed.
- The separate real-model repair smoke reached `needs_review` with all seven
  protected checks passing, seven model turns, six tool calls and 8,415
  observed tokens. This remains one synthetic repair, not a reliability rate.
- Fresh model-free re-verification passed seven real-container checks with
  zero model calls/tokens and refused an out-of-scope candidate before
  execution (`candidate_scope`). Neither path published a candidate.
- A configured `testing/` directory reproduced the false missing-tests finding
  before the analyzer fix. The running API and separate worker now recognize
  it through `testpaths` without executing tests. New regressions cover absent,
  malformed and unsafe paths, and configuration-only changes invalidate the
  analysis fingerprint within the bounded manifest scan.
- The isolated review branch passed **873 Python tests** with **87.86%
  branch-inclusive coverage** against the unchanged 84% gate on Python 3.12.
  Real-container tests used the explicitly selected local Linux/arm64 image
  and Docker context. Ruff, Python compilation and installed dependency
  consistency also passed. This local run did not re-run the SQL/browser-auth
  suites or the Python 3.11/3.13 matrix.
- Live production desktop/mobile browsing found no page errors or horizontal
  overflow in the public/guest routes. Evidence downloads and guest brief/
  storyboard exports worked. Supabase Auth health/settings returned `200`;
  GitHub authorization redirected to GitHub, but sign-in was not completed.
  The production API did not expose the three Reviewed Evolve tables. That
  is not a completed migration or authenticated execution verification.
- The live hosted `/api/health` incorrectly returned `200 text/html` through
  the SPA fallback. The source rewrite now excludes reserved backend,
  self-hosted and health paths. Browser smoke reads the actual configured
  regex rewrites instead of maintaining a different fallback rule; it failed
  before the fix and passed afterward, including ten HTTP-404 boundary
  checks and the existing desktop/tablet/mobile flows. This source fix does
  not itself change the production deployment.

Local execution is not an always-on hosted worker. Continuous hosted operation
still requires an approved host/capacity plan, a dedicated registered worker
session, the applicable migration/configuration and operational ownership.
Existing historical evidence below is unchanged.

## Reviewed Evolve — local integration verification, 2026-11-12

Implemented on the existing PostgreSQL work/run/lease authority, with a supervised worker and the project UI. Read-only agent roles use Pydantic AI 2.67.0 and local schema-constrained Ollama responses. Native file tools remain confined to the code editor; the operator's check expectations, grants and execution policy stay outside model control. No competing scheduler or paid model fallback was added.

Exercised evidence:

- **863 Python tests passed; 87.59% branch-inclusive coverage**, against the unchanged 84% gate, on Python 3.12/macOS with real Linux/arm64 Docker checks where configured. The Python 3.11/3.13 CI matrix was not run locally.
- All five SQL authorization/lifecycle suites passed against isolated native Supabase with Auth, PostgREST and Storage. The forward migration also applied repeatedly. Existing analysis behavior remained covered alongside Evolve stage-order, source/configuration, artifact, approval and diagnostic-memory guards.
- Ruff, Bandit, compilation, editable installation/dependency consistency, Studio contract checks and both hosted/self-hosted builds passed. The optional Three.js chunk-size advisory remains visible.
- The real browser/worker smoke completed with `qwen3-coder:30b` as executor and `qwen3:8b` as reviewer. It submitted work in Chromium, closed the browser, killed a worker after requirements, reclaimed the same source as a new attempt, completed all seven reviewed stages, downloaded hash-matching private artifacts, and approved the exact candidate through the browser.
- All **eight** operator-owned behavior checks passed on a disposable public Click snapshot. This was an explicitly requested `memoryview` extension to `click.utils.make_str`, not a claim of an upstream bug, a PR or a customer result. Source commit: `e38188e9e205005d5af5f9e59df51904c984586a`.
- Final run: `62ec954c-e07c-460c-b534-52ec89b095d1`; candidate archive SHA-256: `94190b67616e6c412fc2382ae036c03b47e1063241a5e1e798a93570660cb733`. Five candidate lessons were recorded with complete indexed decisions; human activation/revocation and exact-scope retrieval boundaries were exercised.
- Concurrent duplicate submission, conflicting input, wrong-digest approval, worker self-approval, viewer/outsider denial, late completion after cancellation, and live cancellation/revocation passed. Revoking a worker cancels its attempt and requeues still-eligible work for another authorized worker; cancelling a work item is a separate action.
- Desktop and expanded-review layouts at **390px and 320px** passed the no-horizontal-overflow check. Real layout inspection exposed and corrected intrinsic grid growth from long event digests and unreadably narrow artifact labels; content was not hidden to clear the check.
- A separate real-auth continuous idle service held its credential-directory lock, rejected a second service sharing that session, persisted the rotated credential and stopped cleanly on SIGTERM. The supplied systemd user unit was not enabled on this macOS host.
- PR preparation updated the existing Evolve storyboard to version 4 with reviewed execution, exact-candidate decisions and scoped lessons. Story contracts, both Studio builds and the real Chromium navigation/contextual-export smoke passed again. The storyboard remains an unverified narrative, not live execution footage.

Review captures from the recorded local integration run: [desktop review and approval](media/reviewed-evolve-desktop.png) and [320px mobile controls](media/reviewed-evolve-mobile.png). These are crops of real UI captures using disposable local accounts and a public repository fixture, not production/customer screenshots. Raw operator configurations, credentials, source archives and execution traces are not attached.

Qualification retained the failed attempts. Earlier model/adapter combinations produced missing native tool calls, invalid/incomplete structured output, rejected plans, failed checks or incomplete lesson decisions; none became approved candidates. The completed path uses an agentic tool model, native JSON schemas with their instructions actually delivered, complete zero-based lesson identifiers, and unchanged deterministic acceptance checks. These runs are integration/debugging evidence, not a controlled model comparison or an automated learning gain.

Executor model digest: `06c1097efce0431c2045fe7b2e5108366e43bee1b4603a7aded8f21689e90bca`. Reviewer digest: `500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`. Private source, configuration and raw evidence remain operator-owned; only bounded, sanitized manifests and registered candidate/patch bytes are project-readable. Worker restart no longer applies the analysis scratch sweeper to retained Evolve evidence.

Deployment still requires the new migration/private bucket, dedicated registered worker identities, approved local model/image/configuration, capacity limits and operational ownership. Strong isolation for arbitrary customer code, backup/restore qualification, billing, automatic customer-cloud provisioning and an operated availability commitment remain separate gates.


## Workspace and legacy lifecycle ordering — source candidate, 2026-11-09

Outcome contract: a delayed list/detail/error or an acknowledgement from an abandoned workspace instance must not replace newer navigation, selection or unsaved input. A successful mutation consumes only the draft it submitted. Current-request failures must remain visible.

- Workspace mount and post-mutation reads share a generation and liveness guard, including failures; intentional new-workspace selection survives refresh. Abandoned save/create callbacks cannot rewrite shared selection. Only the submitted settings draft is cleared.
- Legacy navigation commits list/detail data, rendering and errors only for its current request generation, preserving the newer page and draft when an old response arrives.
- Real loopback API/Auth/browser reproductions failed before these fixes. The integrated source passed 12 collaboration cases and a separate 13-check legacy API smoke; permanent regressions are in `collaboration_race_smoke.py` and `ui_smoke.py`. The legacy static-server regression uses explicit API fixtures; it is not the real-API proof.

This main-compatible change is separate from controlled repair: no policy/schema/worker change, state-machine dependency, auth/storage migration, deployment or GitHub publication capability is added to the app. Existing storyboard journeys remain accurate; these are lifecycle corrections, not a new advertised feature. Exact PR-head verification is recorded on its GitHub checks.

## Candidate re-verification and documentation alignment — 2026-11-04

The local CLI now exports a changed candidate as private `candidate.zip` and accepts `--candidate-zip` for a new model-free verification run. It compares normalized inventories and file bytes against the original source and write allowlist before candidate execution, reproduces the defect and checks preservation on the baseline, then runs every declared final case in fresh bounded containers. It does not trust an old success claim or modify the source archive. [Commands, limits and receipt semantics](IMPLEMENTATION.md#candidate-export-and-model-free-re-verification).

Exercised evidence:

- `smoke_reverify.py` passed seven behavioral cases with a deliberately nonexistent model configuration, **zero model calls and zero inference tokens**, and rejected an out-of-scope edit before execution (`candidate_scope`).
- Real Qwen3 8B repair run `369041c04db04083ac1b13a12f8913c2` exported a candidate. Fresh verification run `cc564a7c99e54b1eb81f68ef49127842` passed the same seven cases with zero model calls/tokens. Candidate archive/tree, configuration and check-suite digests matched across runs. Implementation digest: `9e0da006aecffd8242d4aa98f35807720d23e6e57b6adb42b795aa4dd90bc19a`.
- **630 Python tests passed**, **87.47% branch-inclusive coverage**, Ruff, Bandit, compilation and dependency consistency passed. Subprocess regressions now explicitly use the current checkout rather than an unrelated editable installation; the single-folder archive fixture preserves its intended layout before testing export/re-import.
- Hosted and self-hosted builds, real Chromium navigation/download/history flows, local cookie/ZIP/cancellation flows and reduced-motion checks passed. The broken self-hosted Font license link was reproduced and repaired with an explicit static route, not a wider filesystem exposure.
- All 38 Markdown documents were reviewed for current design, goals, storage/identity boundaries and pricing/release claims. Local links/anchors were checked; historical evidence, legal notices and original ADR decisions remain dated and intact. Advisor results must reflect actual observations, not assumed cleanliness.
- Nine storyboard contracts and the Remotion TypeScript gate passed. The [12-second re-verification storyboard](media/candidate-reverification-storyboard.mp4) was rendered and its three scenes inspected. It is a captioned workflow explanation, not a recorded agent session or customer result.

These are additional implementation checks on the same synthetic task family, not new real-repository qualification or benchmark results. No paid service, billing path, hosted coding worker or production rollout was enabled. The existing Starlette/httpx deprecation and optional Three.js size advisory remain visible.

## Evidence-led public UI and pricing — source verification, 2026-11-04

The public experience now focuses on small teams reviewing maintenance changes: an evidence-led Home, a dedicated `/pricing` route, updated About/What We Do, consistent navigation and a downloadable **synthetic local repair example**. Community is $0 software with a capacity-limited free hosted preview. Team is a **proposed $49 USD/workspace/month for up to five builders**; paid features, billing and hosted compute are not enabled. [Pricing, hypothetical economics, effort allocation and YC evidence gates](PRICING.md) distinguish the product plan from observed customer results.

The example JSON and patch were extracted from the recorded local run below, without private host paths or raw prompts. Their patch digest matches the original. They are historical build assets, not a live agent feed or customer/benchmark result. The self-hosted API exposes only those two additional static filenames; other dotted routes remain blocked.

Local verification:

- **604 Python tests passed**, **87.13% branch-inclusive coverage**, Ruff and Bandit passed. The checkpoint commit from PR #47 is included: that PR was merged into the feature branch after PR #46's main snapshot, so its already-reviewed change was carried forward rather than silently lost.
- Hosted and self-hosted production builds passed. Real Chromium exercised Pricing reloads, breadcrumbs, cross-page evidence-anchor focus/scroll, free-workspace entry, JSON/patch downloads with matching hashes, existing draft/history/export behavior and the optional spatial viewer.
- The actual self-hosted API also passed local cookie login, ZIP intake, analysis cancellation and reduced-motion lifecycle checks at desktop/tablet/mobile sizes.
- **24 public route/viewport combinations** (six routes at 1440, 768, 390 and 320px) had no document overflow or violations in the selected axe-core WCAG A/AA rules. A 320px pricing-grid overflow was fixed at the grid minimum, not hidden with clipping. This is not full accessibility certification or physical-device coverage.
- A blocked example request showed an explicit unavailable state without a verification verdict or fabricated record.
- All **eight** storyboard contracts and Remotion TypeScript checks passed. The three-scene `proof-and-pricing` composition rendered as a 12-second, 1920×1080 H.264 storyboard and its scenes were inspected. The title's containing block was corrected after visual review. This is a captioned storyboard, not recorded application execution or a YC founder video.

Screenshots: [Home desktop](media/yc-home-desktop.png), [Home mobile](media/yc-home-mobile.png), [Pricing desktop](media/yc-pricing-desktop.png), [Pricing mobile](media/yc-pricing-mobile.png). [Rendered pricing storyboard](media/yc-pricing-storyboard.mp4).

This is a review/preview candidate, not a commercial production launch. No payment method, paid service or YC affiliation was added. Commercial hosting entitlement, actual customer validation, founder-verified application facts and the remaining hosted execution gates are still prerequisites. The existing optional Three.js chunk-size advisory and Starlette/httpx deprecation warning remain visible; no Lighthouse or field-performance claim is made.

## Durable local repair checkpoints — verification, 2026-11-04

The local coding CLI now persists progress before model/tool admission and independent verification, and after completed results. Receipts retain the phase, attempted work, observed usage, pending token reservation and source identities when the controller is interrupted. Each completed edit is checkpointed as an unverified patch with its digest. Checkpoint storage failure stops new work, and failure to commit the terminal receipt demotes the verified artifact.

A real child-process SIGKILL test reproduced the previous defect: a controller already inside its first model call left a receipt claiming zero turns. The repaired test and all eight SIGKILL/SIGTERM boundary cases passed, covering initial inference, inference after an edit, a development-check tool and final verification. They use deterministic paused proposals/check boundaries with real-container baselines; they are not live-model quality tests. Storage-failure and complete-edit-reversion regressions also passed.

Local verification: **604 Python tests passed**, **87.17% branch-inclusive coverage** against the unchanged 84% gate, Ruff, Bandit, compilation and dependency consistency passed. One existing Starlette/httpx deprecation warning remains. A separate real Qwen3 8B/Docker repair passed all seven behavioral checks, with six model turns, five tool calls and 6,852 observed tokens. Its receipt finished with zero unsettled reservation and matching candidate/verified patch hashes.

Live evidence: run `f635c7c92c6b4e5fbea11a0d35d20def`, implementation digest `bb510466f1a2f484f0a82ecb83be4a4439e132b19a4406d88fee0183aaf2c09f`. This improves interruption accounting and diagnosis, not automatic resume/replay, abandoned-container cleanup, host-power-loss recovery, durable hosted coding or 24/7 service. The trace is ordered JSONL, not a hash chain; the previous documentation overstated that property. [Receipt semantics and limitations](IMPLEMENTATION.md#evidence-and-limitations).

## Fixed local repair loop — execution verification, 2026-11-02

The separate `python -m oryveta_engine.coding_runtime` CLI now performs model-driven edits of an operator-selected ZIP in a disposable workspace, with a versioned configuration, exact file grants, pinned local model/image identities, bounded tools/execution and independent controller-owned JSON checks. It emits a review candidate, not a commit, PR or deployment. [Setup and limitations](IMPLEMENTATION.md#local-verified-repair-cli).

Real local Qwen3 8B and Linux/arm64 Docker execution repaired the numeric-version ordering defect in `scripts/smoke_coding.py`. The model edited only `versions.py`; the input archive was unchanged. All **seven** development/acceptance cases passed, covering numeric component ordering, prefixes, stable equivalent versions, original spelling, empty input and invalid-input behavior. Acceptance inputs/expected values were kept out of model context. The successful run used **six model turns, five tool calls and 6,852 observed tokens**.

The first live attempt failed after 20 turns because the model repeatedly omitted the edit's required `path`. That failed receipt was retained. After generic schema diagnostics were made actionable, the model corrected its own argument on the next turn and completed the repair. No task-specific patch or implicit path was supplied by the controller. Two identical tool/check failures on the same source revision now terminate the run with `no_progress`; an intervening edit permits another attempt.

Evidence identity: final run `e4c2623e212e4276965c08728879b2e3`, model digest `500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41`, implementation digest `7be316eb7193b7fdf9ab3ac4afd9608f1c4ed19cc846d352b0e42767f7c8dbb7`, patch digest `232f8b30bf9744f3f12931482aec1a083d12b613e02827e88e15b9c90f694744`. Full private local receipts retain configuration, baseline/final results, model/tool events and runner provenance.

Final local gate: **593 Python tests passed, 87.07% branch-inclusive coverage** against the unchanged 84% floor; Ruff passed. Compilation and dependency consistency also passed. Overflow/cancellation/timeout tests exercise actual subprocess and container cleanup. The output-overflow pipe leak found during validation was fixed and its EOF regression passed; only the existing Starlette/httpx deprecation warning remained. Real-model inference is a separate smoke, not a mocked test result.

Linux preflight exposed quota rounding above the configured CPU ceiling. The runner now uses an explicit downward-quantized quota; the original strict kernel-bound assertion remains intact. The container uses a dedicated scratch mount rather than system `/tmp`; targeted real-container CPU/tempfile/credential checks and the unchanged Bandit gate passed locally after these changes.

This proves one synthetic repair integration—not a benchmark success rate, real-repository qualification, hosted coding, production sandbox assurance or 24/7 operation. The web/API analysis flows remain unchanged. No paid provider, hosted inference key, automatic publication or learned/self-modifying policy was enabled.

## Orbital studio UI — browser verification, 2026-10-29

The web interface has been redesigned across Home, About, What We Do, sign-in, workspace navigation, project and conversation views, Start New/Evolve briefs, Demo Studio and local execution. It uses self-hosted Geist typography, a shared off-white/cobalt palette, dark product navigation, original SVG artwork and an explicitly opened 3D artifact viewer. Product capabilities and authorization boundaries are unchanged.

- Hosted and self-hosted production builds pass. **302 Python tests**, Ruff and all seven storyboard/security-scan contracts passed.
- Real Chromium flows passed at desktop/tablet/mobile widths: routing and browser history, drafts and exports, local cookie login, ZIP intake, cancellation, and reduced-motion behavior. A real one-off worker also completed the synthetic source analysis shown in the refreshed UI evidence.
- The spatial regression exercises actual canvas rendering, a visible chapter change while paused, a stable paused frame, live reduced-motion teardown, semantic content and close-focus restoration.
- Real isolated Supabase email/new-tab PKCE, project roles/invitations, private-session isolation and revocation passed. All **eight** collaboration response-order cases passed; no auth or database rules were loosened.
- **48** public/guest route/viewport combinations at 1440, 768, 390 and 320px had no horizontal overflow or violations in the selected axe-core WCAG A/AA rules. This is not a full accessibility certification or a physical-device test.
- Initial Home JavaScript is **438,846 decoded bytes**, down from **1,058,449** on the previous deployed page (**58.5% less**). Three.js is absent from initial requests, Motion is removed, product CSS is deferred, and the public loading-placeholder/footer shift is removed. Controlled local desktop/mobile runs recorded Home CLS `0`; deployed lab timing evidence is recorded with the UI PR, not treated as field performance.

The design references, original-asset/Geist licensing, screenshots and motion recording are documented in [DESIGN-SYSTEM.md](DESIGN-SYSTEM.md). This work does not deploy a continuous worker, enable model-driven coding or change provider plans.

## Unattended worker service — source verification, 2026-10-29

The analysis worker now has a container-oriented `factory_service` entry point. It initializes a private credential from a secret only when no persisted file exists, preserves rotated sessions across restart, excludes another service using that private directory, drops root after mounted-volume initialization, and handles SIGTERM through the existing worker teardown. Invalid persisted state is refused rather than replaced by a stale bootstrap.

Local verification: **320 Python tests passed**, with **85.27% branch-inclusive coverage** against the 84% gate; Ruff and Python compilation passed. An actual CLI smoke exercised private first-start storage, restart with a rotated credential and corrupt-state refusal without network or real credentials. A reproduced `0600` FIFO startup hang is now rejected as a non-regular credential file. The CI gates additionally exercise real Supabase/GitHub analysis through first-start/restart, continuous-service SIGTERM, and credential preservation/privilege drop across replacement Docker containers.

This is a deployable source change, **not a hosted rollout**. Railway authorization, actual free-plan entitlement/capacity checks, persistent worker operation and model/isolation compute remain outstanding. No payment method, paid plan or paid inference fallback has been enabled.

## Production runtime rollout — 2026-10-25 UTC

The Vercel production deployment for merged commit `1c3e731c2d4b3ffd434dcfd5719fb57b679b658c` succeeded. The reviewed `durable_factory_runtime.sql` and `retained_attribution_and_lease_clock.sql` migrations are now applied to Oryveta project `nydtmiseclkwauiepqxn`; existing prerequisite migrations were not replayed.

- All four public runtime tables and the private lease table have RLS enabled. Anonymous reads and direct authenticated writes are denied; authenticated callers cannot read private leases. All 15 exposed security-definer RPCs have fixed empty search paths and deny anonymous execution.
- `production_auth_smoke.py --runtime` passed against the deployed site and API: browser-submitted public-repository analysis survived browser closure, a separately authenticated **one-off local worker** completed it, and the downloaded JSON matched the stored result. The worker rotated its ordinary session and received no administrative key.
- Production cancellation rejected a late heartbeat/completion; worker revocation removed access. Deleting the cancelling/invited account preserved terminal metadata, and a new account at the same email address inherited no project or chat access.
- Five controlled test identities and their application rows were removed. An independent catalog/data query found no release-test accounts, workspaces, projects, chats, registrations, work items, runs, events or leases remaining. Provider audit logs may remain.
- Security advisors still report the intentional authenticated-only `SECURITY DEFINER` RPC pattern and disabled leaked-password protection. The RPCs require their reviewed actor/role/lease checks; switching them to invoker mode would break the no-direct-write contract. Supabase leaked-password protection requires Pro or above, so no paid plan was enabled. The advisor output is not claimed to be clean.

**Still pending:** an authorized always-on worker host and measured free-tier capacity. This rollout proves the production control plane and one-off execution path, not 24/7 availability, model-driven coding, host recovery or enterprise readiness.

## Auth and collaboration changes

PR #31 is deployed to Vercel production. Its atomic project/collaboration migration is applied to Supabase, with RLS enabled and direct client mutation grants denied on all four new tables. Production GitHub sign-in and deployed multi-user project/private-session authorization have been exercised. This release does not add a hosted coding factory.

The React Studio builds a hosted `dist` and a self-hosted `dist-local`. FastAPI serves the latter at `/studio/`; the legacy `/` remains a separate self-hosted surface. Hosted Supabase identity and local FastAPI engine sessions are deliberately separate. No hosted engine bridge exists.

**Identity:** Supabase email links use PKCE with shared browser storage; identity is verified with `getUser()`. GitHub provider discovery is dynamic. The production site URL and exact redirects are configured, and GitHub OAuth is enabled using an identity-only OAuth App. A real GitHub consent/callback reached the production origin and `/auth/v1/user` returned 200. Existing email identities are not silently merged with a new GitHub identity.

**Projects:** PostgreSQL RLS and narrow RPCs enforce owner/admin/engineer/reviewer/viewer roles. Pending email or immutable-user-bound alias invitations confer no project access. Acceptance is atomic; replay cannot recreate a revoked grant. Reassigned aliases cannot silently upgrade an invitation for the former owner. Workspace membership and project membership are distinct.

**Private sessions:** Existing `chats`/`chat_shares` remain owner-private until explicitly shared and accepted. A project association grants no conversation access; a conversation guest does not gain project access. The browser cannot rewrite the association. Automatic external invitation emails are not implemented.

## Exercised verification

- Actual Supabase CLI 2.121.0 native PostgreSQL 17, Auth/GoTrue, PostgREST and Mailpit; no mocked auth responses.
- Transactional workspace and project RLS suites, including anonymous/unauthorized access, roles, owner protection, project/session boundaries, revoke/replay and the failing-before/passing-after alias-reassignment regression.
- Production-built React Studio in headless Chromium: actual email link opened in a new tab, original-tab session restoration, three users, project create/invite/accept, read-only mutation denial, session-only sharing, project/admin-self revocation, sign-out and desktop/mobile-width rendering. The new-tab PKCE regression failed before the storage fix and passed afterward.
- Python suite: 151 tests passed. Ruff and the seven storyboard/security-scan contracts passed.
- Vercel-target build succeeds for the canonical configuration; a privileged browser key and a Supabase origin absent from the deployed CSP are rejected before building.
- Exact-head GitHub preflight and PR checks passed, including Python 3.11–3.13, security/Docker, React browser QA and the real local Supabase integration.
- Production browser OAuth: identity-only GitHub consent, production callback, verified user and a Projects page without schema errors.
- `scripts/production_auth_smoke.py`: three controlled production identities authenticated through the real Auth password grant; ordinary user sessions exercised the deployed create/invite/accept/read-only/session-sharing/revocation paths and mobile rendering. The admin key only provisioned/removed test identities, never entered a browser. All three test identities and their cascading application rows were removed; cleanup was independently checked.

Local Mailpit coverage is not external email delivery. Production GitHub OAuth and authorization checks are separate evidence from the API-issued test-session setup; the latter does not claim email or OAuth-consent coverage. The default hosted SMTP remains limited and unverified for general delivery. Physical mobile devices, a 24-hour worker soak, enterprise recovery and uptime remain unproven. The existing lazy Three.js size advisory is not hidden.

## Runtime and collaboration hardening — local verification, 2026-10-24

- Worker results observed after the execution deadline are rejected. Process-group cleanup also stops helpers when their leader has already exited. Raw control-plane responses and protocol-error text cannot expose reflected credentials through the normal error/traceback paths.
- Conversation details and sharing controls remain tied to their chat. Old refreshes cannot hide a newly created conversation. Delayed message, conversation, invitation and project-save acknowledgements preserve newer drafts, including after navigation.
- The conversation view shows the newest 200 messages, including newly accepted messages beyond the old cutoff, and announces omitted older history.
- The forward migration `retained_attribution_and_lease_clock.sql` permits deletion of attribution accounts while preserving terminal timestamps/state and refusing inherited grants. Lease timing uses wall-clock observations after locks: a 17-second lock wait still returned a fresh 15-second lease in the real concurrency test.
- A suspected workspace-cascade conflict did not reproduce. Its existing foreign key was kept; successful workspace deletion and forbidden standalone registration deletion now have regression coverage.

Verification before rollout: **302 Python tests passed**, all four SQL suites passed, all **10 concurrent-session cases** passed, and all **8 real-browser collaboration ordering cases** passed. Existing real Supabase email/PKCE, project/session authorization and compiled desktop/tablet/mobile navigation checks passed. The real GitHub worker smoke also passed completion, rotating credentials, crash recovery, cancellation and revocation. Production rollout evidence is recorded above.

## Product explanation and navigation — local verification, 2026-10-24

The product explanation now starts with project planning, repository analysis and private collaboration. Public pages, workspace introductions, demo scripts, metadata, the legacy interface, historical prototype and product docs distinguish hosted features, self-hosted tools and the planned AI software factory.

Normal pages no longer show generic Back controls. Demo Studio provides **Back to brief**, including direct links, while preserving the draft and returning keyboard focus to the Brief tab. Shared gutters, readable supporting text, explicit mobile workspace navigation, larger touch targets and restrained hover feedback keep the existing visual style consistent.

Exercised verification:

- Python suite: **295 passed**; Ruff, JavaScript syntax and seven storyboard/security contracts passed.
- Hosted and self-hosted production builds passed. Chromium exercised navigation, demo return, draft retention and contextual exports at desktop, tablet and mobile widths. The self-hosted path also exercised real local login, ZIP analysis and cancellation.
- Real local Supabase/Chromium collaboration passed: new-tab email/PKCE login, project invitations and viewer denial, private-session sharing and isolation, revocation and sign-out.
- Additional 320px/768px browser scenarios preserved drafts and focus after demo return. Eight signed-out routes at 1440px and 390px produced no horizontal overflow or axe-core 4.10.3 violations for the selected WCAG A/AA rules. This is automated coverage, not a full accessibility certification or a physical-device test.
- Legacy browser flows passed, with the existing auth-adapter mock clearly distinguished from the real Supabase checks. Historical prototype checks now exercise escaped draft export, local-only repository preview and navigation instead of asserting marketing phrases. They cover the repaired inline-script parse error and the missing mobile Activity link.

These source/local checks preceded the production UI rollout. Free worker hosting still requires provider authorization and measured allowance fit; no card, paid plan or paid inference fallback has been added.

## Durable runtime candidate — local verification, 2026-10-23

Stage 2 implements real project-authorized public-repository analysis, not an empty queue or a coding agent. Work items, attempts, events, leases, checkpoints, cancellation, creator/worker revocation and source pins are persisted in Supabase. The browser can submit, inspect, cancel and download a completed report independently of the worker.

Exercised against isolated native Supabase and real GitHub downloads:

- SQL authorization/transition suite and all nine concurrent PostgreSQL-session cases pass: cancellation/completion, reclaim, registration revocation, concurrent source pinning and idempotent admission.
- A separately authenticated worker completed `pallets/click` analysis (91 source files) after the submitting session signed out; its rotating credential stayed private.
- SIGKILL recovery stopped the orphaned child, reclaimed its expired lease, swept its snapshot directory and completed attempt 2 at the pinned commit. Cancellation and revoked registrations could not publish late results.
- Production-built Chromium UI submitted work, closed the page, reopened the completed report and downloaded the persisted JSON. A new queued run did not show the previous run's result and could be cancelled.
- Python suite: **295 passed**. Ruff and all seven frontend storyboard/security-scan contracts pass. A startup-race regression and a separate actual-child-entrypoint smoke prove that a worker dying before child initialization produces exit 3 and no result.

These initial checks proved local runtime behavior. The production database and one-off execution path were subsequently verified as recorded above; no always-on worker host is configured. A host-reboot/restore drill, 24-hour soak, model-driven code changes and an availability commitment remain unproven. Worker operation, credential limitations and source-pin semantics are in [OPERATIONS.md](OPERATIONS.md), [IMPLEMENTATION.md](IMPLEMENTATION.md) and [API.md](API.md).

## Existing engine and product boundaries

The local FastAPI/SQLite worker supports deterministic starter repositories, bounded ZIP/public GitHub snapshots, read-only heuristic analysis, cancellation/result fencing and exports. Analysis includes bounded full-file fingerprints, manifest hints, AST-based Python security checks and explicit truncation. Imported code is not executed or modified autonomously.

Demo Studio edits contextual storyboards; exports remain unverified drafts. Local Remotion rendering and model/benchmark demonstrations do not establish application-generation correctness.

`oryveta_engine.learning` compares submitted evidence and requires human review. It does not authenticate execution evidence, train a model, retrieve cross-session memory or promote its own production harness.

**Not implemented:** hosted factory execution, production-isolated arbitrary customer-code execution, full knowledge graph/analysis, hosted autonomous Evolve fixes, AI-native application/package rewriting, custom Start New application generation, project on-call telemetry/correlation/repair, GitHub App repository publication, Slack integration, native mobile distribution, continuously running recursive improvement, enterprise SSO/billing or an availability SLA. The separate local repair CLI above does not provide these product capabilities.

See [identity and testing](IDENTITY-WORKSPACES.md), [architecture](ARCHITECTURE.md) and the [staged roadmap](ROADMAP.md). A source change, local test, preview deployment and production release are different evidence levels.
