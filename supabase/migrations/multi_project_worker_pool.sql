-- Multi-project worker discovery: allows a provisioned factory worker
-- identity (cloud supervisor or BYO user worker) to discover which enabled
-- projects it is registered for and which project currently has pending work,
-- without widening RLS or altering existing single-project RPCs.
--
-- Apply AFTER supabase/migrations/cloud_worker_demand.sql.
-- Re-appliable and additive: creates two read-only SECURITY DEFINER RPCs.

begin;

do $pool_preflight$
begin
  if to_regprocedure('public.evolve_work_pending(uuid)') is null then
    raise exception 'this migration requires supabase/migrations/cloud_worker_demand.sql';
  end if;
end
$pool_preflight$;

-- Lists project IDs where the authenticated service worker holds an enabled
-- registration. Ordered deterministically by registration time.
create or replace function public.list_worker_projects()
returns table(project_id uuid)
language plpgsql stable security definer set search_path='' as $$
declare
  v_actor uuid := (select auth.uid());
begin
  if v_actor is null then raise exception 'authentication required'; end if;
  if not private.is_service_worker_identity(v_actor) then
    raise exception 'worker identity is not a provisioned factory worker service identity';
  end if;
  return query
    select pw.project_id
      from public.project_workers pw
     where pw.worker_user_id = v_actor
       and pw.enabled
     order by pw.created_at asc, pw.project_id asc;
end
$$;
revoke all on function public.list_worker_projects() from public, anon;
grant execute on function public.list_worker_projects() to authenticated;

-- Returns the project_id of the oldest queued or expired-lease Evolve work
-- item across all projects registered to this worker identity, or NULL when
-- idle. Mutates nothing and takes no lease.
create or replace function public.next_pending_evolve_project()
returns uuid
language plpgsql stable security definer set search_path='' as $$
declare
  v_actor uuid := (select auth.uid());
  v_project uuid;
begin
  if v_actor is null then raise exception 'authentication required'; end if;
  if not private.is_service_worker_identity(v_actor) then
    raise exception 'worker identity is not a provisioned factory worker service identity';
  end if;
  select candidate.project_id into v_project
    from (
      select w.project_id, w.created_at as sort_ts
        from public.work_items w
        join public.project_workers pw
          on pw.project_id = w.project_id
         and pw.worker_user_id = v_actor
         and pw.enabled
       where w.kind = 'evolve'
         and w.status = 'queued'
         and w.cancel_requested_at is null
      union all
      select r.project_id, r.lease_expires_at as sort_ts
        from public.factory_runs r
        join public.work_items w on w.id = r.work_item_id
        join public.project_workers pw
          on pw.project_id = r.project_id
         and pw.worker_user_id = v_actor
         and pw.enabled
       where w.kind = 'evolve'
         and r.status = 'running'
         and r.lease_expires_at < clock_timestamp()
    ) candidate
   order by candidate.sort_ts asc
   limit 1;
  return v_project;
end
$$;
revoke all on function public.next_pending_evolve_project() from public, anon;
grant execute on function public.next_pending_evolve_project() to authenticated;

commit;
