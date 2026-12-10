-- Cloud worker demand: one read-only question a registered Evolve worker may
-- ask before it spends money. A cloud supervisor that can only execute work by
-- renting a disposable sandbox needs to know whether this project has Evolve
-- work to settle *before* it rents one, and it must learn that without taking
-- a claim, a lease or an attempt - so that the sandbox it then rents is the
-- thing that claims, exactly as a long-lived worker does today.
--
-- Apply AFTER supabase/schema.sql,
-- supabase/migrations/private_chats_and_explicit_sharing.sql,
-- supabase/migrations/projects_and_project_membership.sql,
-- supabase/migrations/durable_factory_runtime.sql,
-- supabase/migrations/retained_attribution_and_lease_clock.sql and
-- supabase/migrations/reviewed_evolve_runtime.sql, in that order.
-- This file is re-appliable and owns exactly one new function. It re-owns
-- nothing: no table, column, constraint, policy, grant or existing function is
-- altered, and no existing authorization check is relaxed.
--
-- Boundaries this migration keeps:
--   * It is a hint, not an entitlement. The answer is a bare boolean. It names
--     no work item, no attempt, no run, no lease token and no goal, so a caller
--     learns only that claiming is worth a try. public.claim_evolve_work
--     remains the single path that hands out work, and the single path that
--     reclaims an expired attempt or settles a request no worker may run.
--   * The same identity gate as the claim. A caller must be authenticated, must
--     be a designated factory worker service identity, and must hold an enabled
--     registration on this project - the three checks public.claim_evolve_work
--     makes, with the same three messages, so a supervisor handles a refusal
--     from either call identically. anon holds no execute privilege.
--   * It mutates nothing. The function is STABLE, which makes that a server
--     guarantee rather than a promise: PostgreSQL refuses any write inside it.
--     Asking the question therefore cannot expire a stale attempt, fence an
--     unauthorized request, spend an attempt or write an event.
--   * It is judged on the server's clock. Lease expiry is compared against
--     clock_timestamp(), the same wall clock private.expire_stale_runs and
--     every worker transition use, never against a client-supplied time.
--   * It is deliberately honest about work that needs no model. A queued row
--     whose remaining attempts are exhausted, or whose requester has lost their
--     editing role, is still demand: the claim that follows settles it
--     terminally and hands out nothing, which is the cheapest possible
--     resolution and the only one that stops a request from sitting queued
--     forever. The alternative - hiding such rows - would leave a project with
--     invisible, permanently unsettled work.

begin;

-- ---------------------------------------------------------------------------
-- 0. Preflight
-- ---------------------------------------------------------------------------

-- This file answers a question about reviewed Evolve work using the identity
-- rules of the durable runtime. Creating it against a stack that has neither
-- would produce a function that is either always false or always refusing, so
-- this stops instead.
do $demand_preflight$
begin
  if to_regclass('public.work_items') is null
     or to_regclass('public.factory_runs') is null
     or to_regclass('public.project_workers') is null then
    raise exception 'this migration requires supabase/migrations/durable_factory_runtime.sql';
  end if;
  if to_regprocedure('private.is_service_worker_identity(uuid)') is null then
    raise exception 'this migration requires private.is_service_worker_identity from '
      'supabase/migrations/durable_factory_runtime.sql';
  end if;
  if to_regprocedure('public.claim_evolve_work(uuid,integer)') is null then
    raise exception 'this migration requires supabase/migrations/reviewed_evolve_runtime.sql, '
      'which owns the Evolve work kind this function reports demand for';
  end if;
end
$demand_preflight$;

-- ---------------------------------------------------------------------------
-- 1. The hint
-- ---------------------------------------------------------------------------

-- Whether public.claim_evolve_work would have something to do in this project.
--
-- Two kinds of demand exist, and both are reported:
--   * A queued Evolve request that has not been cancelled. This is the same
--     row the claim's own scan selects, minus the per-row decisions the claim
--     makes after locking it (remaining attempts and the requester's current
--     role), because those decisions are how a request gets settled and a
--     supervisor has to turn up for them to happen.
--   * An Evolve attempt the server's clock has already expired. Its work item
--     is still marked running, so the queued scan cannot see it; only the
--     reclaim inside the next claim can recover it. Reporting it is what stops
--     a request from being stranded by a worker that died mid-attempt.
-- An attempt waiting for a human decision is neither: its work item is
-- awaiting_approval rather than queued, and its run is awaiting_approval rather
-- than running, so a candidate sitting in review - whose lease deadline is in
-- the past, because it stopped executing - is correctly not demand. Only the
-- human decision moves it.
--
-- No lock is taken. The claim locks because it is about to transition rows;
-- this function reads, and a hint that is a moment stale is harmless: the claim
-- that follows is the authority on whether work existed, and a claim that finds
-- nothing simply returns no row.
create or replace function public.evolve_work_pending(p_project_id uuid)
returns boolean
language plpgsql stable security definer set search_path='' as $$
declare
  v_actor uuid := (select auth.uid());
begin
  if v_actor is null then raise exception 'authentication required'; end if;
  if not private.is_service_worker_identity(v_actor) then
    raise exception 'worker identity is not a provisioned factory worker service identity';
  end if;
  if not exists(select 1 from public.project_workers w
                 where w.project_id = p_project_id
                   and w.worker_user_id = v_actor
                   and w.enabled) then
    raise exception 'worker identity is not registered for this project';
  end if;
  return exists(
      select 1 from public.work_items w
       where w.project_id = p_project_id
         and w.kind = 'evolve'
         and w.status = 'queued'
         and w.cancel_requested_at is null)
    or exists(
      select 1 from public.factory_runs r
        join public.work_items w on w.id = r.work_item_id
       where r.project_id = p_project_id
         and w.kind = 'evolve'
         and r.status = 'running'
         and r.lease_expires_at < clock_timestamp());
end
$$;
revoke all on function public.evolve_work_pending(uuid) from public, anon;
grant execute on function public.evolve_work_pending(uuid) to authenticated;

commit;
