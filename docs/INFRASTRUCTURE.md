# Deployment, hosting, cost and free-tier constraints

## Required operating behavior

The browser may close while an approved task continues. A lightweight cloud coordinator must persist status, authorizations, job leases and evidence — that coordinator is deployed (Supabase durable analysis control plane). **Continuous autonomous execution still needs an online independent worker**, with explicit resource limits, and no such worker is hosted. No free provider guarantees limitless tasks, persistent GPU usage, or enterprise SLAs.

## Present deployment

- GitHub: https://github.com/suhasaitham22/Oryveta — public Apache-2.0 source repository.
- Vercel: https://oryveta.vercel.app — production alias serving the React Studio browser client built from `apps/web/studio`. It is a browser client with real Supabase identity and persistence, not a static marketing skeleton and not an execution host.
- Hosted and working: Supabase GitHub/email sign-in, workspaces, saved project briefs, project roles/invitations, private conversations, and the durable analysis control plane (work items, leases, bounded attempts, checkpoints, cancellation, pinned sources). Current public routes are `/`, `/about`, `/what-we-do`, `/pricing` and `/sign-in`, with `/workspace/*` behind sign-in. The build also serves the two static synthetic evidence files `repair-example.json` and `repair-example.patch`.
- **Not hosted:** any always-on cloud worker, model inference, code execution, repository writes or automatic repository changes. Production analysis has only ever been completed by a separately authenticated **one-off local worker**; see [STATUS.md](STATUS.md).
- Local/self-hosted only: the Python/FastAPI + SQLite engine with its own identity and worker, the optional local Ollama gateway, and the operator-run local repair/reverification CLI. None of these is deployed as a cloud service, and the hosted site does not call them.

## Target architecture, not a committed vendor lock-in

**Static hosting / integration ingress:** retain the current Vercel GitHub integration within its applicable terms. Cloudflare is a candidate for compliant free static hosting and bounded integration endpoints. It is **not** a reason to duplicate identity or application data in D1, or to run long coding jobs in request handlers: Supabase PostgreSQL is the single hosted authority for identity, grants, durable work and evidence metadata, and D1 is not part of the selected path. See [DATABASE.md](DATABASE.md).

**Remote worker:** a supervised Python service on authorized, continuously available compute, with disposable isolated execution and local model access. No free VM allowance guarantees capacity or uptime; do not depend on promotional credits or idle-resource reclamation exceptions.

**Data:** Supabase Auth/PostgreSQL is the hosted collaboration and durable-work authority; a self-hosted deployment is an alternative with operator-owned maintenance/backups. SQLite remains the **local** FastAPI engine's store for a separate local identity — it is not a second hosted authority and the two identities are deliberately not bridged. The local repair/reverification CLI persists neither: its receipts, traces, patches and candidate archives are private operator-owned files outside both databases. Keep large datasets, models, source and logs in permission-scoped artifact storage, not a duplicate metadata database.

**Free-service limits:** Supabase Free projects may pause and impose capacity quotas. An authenticated account, a deployed control plane and a reachable site are not proof of worker uptime or unlimited execution capacity. The capacity-limited free hosted preview in [PRICING.md](PRICING.md) is not forever-free hosting.

**Vercel:** acceptable for the public preview within approved usage, but Vercel Hobby has restrictions for commercial work. **Commercial hosting eligibility must be settled before any commercial use** — running a free pilot for another organization is not automatically non-commercial. Verify plan entitlement or choose another permissible hosting option; no payment method or paid plan is authorized today. Vercel functions are not a substitute for long-running sandbox workers. The project can move to Cloudflare, self-hosted or appropriately licensed commercial infrastructure later.

## Expected service-to-service flow

Target: web/mobile/Slack → shared authenticated operations → PostgreSQL work and grants → scoped Python worker lease → isolated tool execution → independent verifier → artifacts and audit receipts → permission-checked progress/notifications.

The hosted control plane is deployed. Reviewed Evolve connects durable work to scoped repair, independent verification, private artifacts and human decisions in source, with isolated local end-to-end evidence in [STATUS.md](STATUS.md). No always-on cloud worker operates that path. The standalone CLI remains a separate operator entry point; a successful local canary is not a remote production rollout.

## $0 software vs $0 infrastructure

Apache-2.0 source and open-weight model support have **no Oryveta license cost**. Compute, domains, paid model inference, storage, logs, egress and CI minutes can cost money. The local repair and reverification CLI needs the operator's own CPU/RAM/disk, model weights and Docker host; Oryveta provides none of that and bills nothing for it. Protect users with per-project budgets, rate limits, queueing, resource caps and explicit opt-in before paid resources. No paid resource, card or inference key is authorized in the current state, and no availability or compliance guarantee is offered.

## Non-trial free options checked — 2026-12-08

**Selected:** local openly licensed inference plus the existing isolated Linux
code runner, ephemeral Dev Supabase and the existing hosted Production
database. No paid upgrade, card, new hosted database, remote inference adapter
or automatic provider fallback is introduced. No reviewed provider guarantees
free, unlimited, continuously available compute for life.

| Option | Actual free boundary | Oryveta decision |
| --- | --- | --- |
| Local Mistral / Ollama | Apache-2.0 Ministral 3 weights; no inference API bill or expiring credit | Qualify on owned hardware using the existing pinned local adapter; [recipe and isolation boundary](MODEL-GATEWAY.md#no-api-fee-mistral-repair) |
| [Cloudflare Workers AI](https://developers.cloudflare.com/workers-ai/platform/pricing/) | 10,000 neurons/day on Workers Free; excess calls fail until reset; selected newer DeepSeek/Kimi models require paid billing | Credible quota-limited hosted inference candidate, not an enabled provider. Account authentication and Free entitlement must be verified first; a paid account can incur overage |
| [Cloudflare Containers](https://developers.cloudflare.com/containers/platform/pricing/) / [Sandbox](https://developers.cloudflare.com/sandbox/) | Requires Workers Paid; included usage is not a free plan | Not selected for the zero-new-spend code runner. Free inference does not include free arbitrary code execution |
| [Vercel AI Gateway](https://vercel.com/docs/ai-gateway/faq) | Recurring monthly included credit, explicitly not a trial; restricted models/rates; may require a payment method before use | Not activated. Git-based frontend deployment does not provide an inference entitlement or API credential |
| [Vercel Sandbox](https://vercel.com/docs/sandbox/pricing) | Hobby includes capped sandbox use with no usage overage charge; [Hobby terms](https://vercel.com/legal/terms) restrict use to personal/non-commercial purposes | Possible bounded non-commercial qualification host, not an approved commercial production worker |
| [GitHub Models](https://docs.github.com/en/github-models) / [Actions](https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features) | Models retired July 30, 2026; Actions supports project development/testing/deployment, not a general production service host | Keep public-repository CI for integration checks, not customer inference or a persistent database |
| [Supabase Free](https://supabase.com/pricing) | 500 MB database/project, 1 GB file storage and 5 GB egress allowance; pauses after one week of inactivity; no automatic backups or SLA | Retain the existing Free production project and separate local/CI Dev data; managed branching is not included |
| [Self-hosted PostgreSQL](https://www.postgresql.org/about/licence/) / [Supabase](https://supabase.com/docs/guides/self-hosting) | No software license fee; operator supplies compute, storage, security, backups and availability | Durable software alternative, not free hosted infrastructure. The disposable CLI stack is Dev/test infrastructure, not a production database deployment |

Free chat access is not a free API contract:
[DeepSeek](https://api-docs.deepseek.com/quick_start/pricing),
[Mistral](https://docs.mistral.ai/admin/billing-usage/usage-limits) and
[Kimi](https://platform.kimi.ai/docs/pricing/chat) publish paid API requirements.
Their downloadable model families have different licenses and hardware needs;
do not assume every variant is Apache/MIT or fits a laptop. Full Kimi models
are not candidates for this host's available disk.

Supabase's [two-active-free-project limit](https://supabase.com/docs/guides/platform/billing-on-supabase#free-plan)
applies across organizations where the user is owner/admin, not separately
to each organization. Do not delete an unrelated project, create another
account to evade the limit, or enable paid database branching. Dev local/CI
stacks consume no additional hosted-project slot. D1's free SQLite service
does not replace this application's PostgreSQL Auth/RLS/RPC contracts.

Current account/runtime observations belong in [STATUS.md](STATUS.md).
Recheck provider terms and entitlement before any activation; published free
quotas are not a commitment to preserve prices or capacity indefinitely.

## Environment stages

There are exactly **Dev** and **Production** stages; see [delivery and verification gates](OPERATIONS.md#staged-frontend-release). Dev uses isolated local/CI Supabase and real integration tests, plus guest-only Vercel PR previews. Vercel's provider label `Preview` means Dev, not an additional stage. Production reuses the existing Vercel/Supabase services through the protected Git integration and a reviewed public profile. The retired managed QA/pre-production chain, extra project references and CLI-token promotion are not required. Hosted execution remains deliberately off by operator choice; no worker, paid service or additional managed database is provisioned. Free quotas and pauses remain real limits, not an availability commitment.
