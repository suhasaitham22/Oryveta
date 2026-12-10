-- Consumer-visible regression for public.evolve_work_pending, the read-only
-- demand hint a cloud supervisor asks before it rents a sandbox: who may ask
-- it, what counts as work worth turning up for, and - because a hint that
-- quietly transitioned rows would be a second, unreviewed claim path - that
-- asking it changes nothing at all.
--
-- Run order (psql, ON_ERROR_STOP=1, on a superuser/owner connection to a
-- Supabase stack whose auth and storage schemas and anon/authenticated roles
-- already exist - the local `supabase start` stack with Storage enabled, or a
-- dedicated development project):
--   1. supabase/schema.sql
--   2. supabase/migrations/private_chats_and_explicit_sharing.sql
--   3. supabase/migrations/projects_and_project_membership.sql
--   4. supabase/migrations/durable_factory_runtime.sql
--   5. supabase/migrations/retained_attribution_and_lease_clock.sql
--   6. supabase/migrations/reviewed_evolve_runtime.sql
--   7. supabase/migrations/cloud_worker_demand.sql
--   8. this file
--
-- Requires SQL-editor/owner privileges and intentionally creates synthetic
-- auth.users. Everything here ROLLS BACK, even on success, so no fixture row,
-- storage object or temporary function survives the run. Never run it on an
-- unrelated project.
--
-- What is real and what is staged:
--   * Every submission, claim, heartbeat, stage, artifact registration,
--     completion, failure, cancellation, membership revocation and worker
--     revocation goes through the real RPCs as the authenticated role, with
--     the acting account's id in request.jwt.claim.sub. The hint itself is
--     always called as a client role, never as the owner.
--   * The worker service designation in auth.users.raw_app_meta_data is
--     provisioned by the owner role, because no client role may write it, and
--     storage object rows are written by the table owner, because that is what
--     the Storage service does server side.
--   * An expired lease is staged by moving a deadline into the past of
--     clock_timestamp(), the same clock the runtime judges leases on. That is
--     the only state this file stages directly, and it is staged on
--     public.factory_runs exactly as the reviewed Evolve regression does.
--
-- Fixture identifiers cross the role switches in transaction-local settings,
-- because one DO block cannot share variables with the next.

begin;

-- ---------------------------------------------------------------------------
-- 0. Structure: the hint is a hardened, provably read-only definer that
--    returns a bare boolean and that anon cannot execute.
-- ---------------------------------------------------------------------------
do $structure$
declare
  v_proc record;
begin
  select p.oid, p.prosecdef, p.provolatile, p.proconfig,
         pg_catalog.pg_get_function_result(p.oid) as result,
         pg_catalog.pg_get_function_identity_arguments(p.oid) as arguments
    into v_proc
    from pg_catalog.pg_proc p
    join pg_catalog.pg_namespace ns on ns.oid = p.pronamespace
   where ns.nspname = 'public' and p.proname = 'evolve_work_pending';
  if not found then
    raise exception 'public.evolve_work_pending is missing; apply '
      'supabase/migrations/cloud_worker_demand.sql before this file';
  end if;
  if v_proc.arguments <> 'p_project_id uuid' then
    raise exception 'the demand hint does not take exactly one project id (%)',
      v_proc.arguments;
  end if;
  -- A bare boolean and nothing else: no work item id, no attempt, no lease.
  if v_proc.result <> 'boolean' then
    raise exception 'the demand hint returns % rather than a bare boolean', v_proc.result;
  end if;
  if not v_proc.prosecdef then
    raise exception 'the demand hint is not a security definer';
  end if;
  -- STABLE is the server-enforced half of "it mutates nothing": PostgreSQL
  -- refuses any write inside it, whatever a later edit might attempt.
  if v_proc.provolatile <> 's' then
    raise exception 'the demand hint is not stable, so its read-only behaviour is not enforced';
  end if;
  if v_proc.proconfig is null
     -- An empty search_path is stored either bare or quoted, never as a
     -- schema list such as search_path=public.
     or not (v_proc.proconfig && array['search_path=','search_path=""']) then
    raise exception 'the demand hint does not pin an empty search_path';
  end if;
  if has_function_privilege('anon', v_proc.oid, 'execute') then
    raise exception 'anon can execute the demand hint';
  end if;
  if not has_function_privilege('authenticated', v_proc.oid, 'execute') then
    raise exception 'the authenticated role cannot execute the demand hint';
  end if;
end
$structure$;

-- ---------------------------------------------------------------------------
-- Fixtures: a project owner, an engineer who submits, an account with no
-- grant at all, and two designated worker service identities in two projects.
-- Addresses are confirmed because invitation acceptance requires
-- private.verified_email().
-- ---------------------------------------------------------------------------
insert into auth.users
  (id,instance_id,aud,role,email,encrypted_password,email_confirmed_at,
   raw_app_meta_data,created_at,updated_at)
values
-- workspace and project owner
('7a111111-1111-4111-8111-111111111111','00000000-0000-0000-0000-000000000000','authenticated','authenticated','oryveta-demand-owner@example.invalid','',now(),'{}'::jsonb,now(),now()),
-- project engineer: submits and cancels the requests this file measures
('7b222222-2222-4222-8222-222222222222','00000000-0000-0000-0000-000000000000','authenticated','authenticated','oryveta-demand-engineer@example.invalid','',now(),'{}'::jsonb,now(),now()),
-- holds no grant on either project and no worker designation
('7c333333-3333-4333-8333-333333333333','00000000-0000-0000-0000-000000000000','authenticated','authenticated','oryveta-demand-stranger@example.invalid','',now(),'{}'::jsonb,now(),now()),
-- designated worker service identity for the first project
('7d444444-4444-4444-8444-444444444444','00000000-0000-0000-0000-000000000000','authenticated','authenticated','oryveta-demand-worker-a@example.invalid','',now(),'{"oryveta_role":"factory_worker"}'::jsonb,now(),now()),
-- designated worker service identity for the second project only
('7e555555-5555-4555-8555-555555555555','00000000-0000-0000-0000-000000000000','authenticated','authenticated','oryveta-demand-worker-b@example.invalid','',now(),'{"oryveta_role":"factory_worker"}'::jsonb,now(),now());

set local role authenticated;

do $tenancy$
declare
  v_owner uuid := '7a111111-1111-4111-8111-111111111111';
  v_engineer uuid := '7b222222-2222-4222-8222-222222222222';
  v_worker_a uuid := '7d444444-4444-4444-8444-444444444444';
  v_worker_b uuid := '7e555555-5555-4555-8555-555555555555';
  v_ws uuid;
  v_p_one uuid;
  v_p_two uuid;
  v_inv uuid;
  v_joined uuid;
  v_reg_a uuid;
  v_reg_b uuid;
begin
  perform set_config('request.jwt.claim.sub', v_owner::text, true);
  insert into public.workspaces(name,slug,created_by)
  values ('Cloud Demand','cloud-demand',v_owner) returning id into v_ws;

  select t.id into v_p_one from public.create_project(
    v_ws, 'Cloud Demand One', 'the project a cloud supervisor serves', 'evolve',
    'https://github.com/octocat/Hello-World') t;
  select t.id into v_p_two from public.create_project(
    v_ws, 'Cloud Demand Two', 'a project this supervisor may not serve', 'evolve',
    'https://github.com/octocat/Spoon-Knife') t;
  if v_p_one is null or v_p_two is null then
    raise exception 'fixture: the project fixtures were not created';
  end if;

  select t.id into v_inv from public.invite_project_member(
    v_p_one, 'oryveta-demand-engineer@example.invalid', 'engineer') t;
  perform set_config('request.jwt.claim.sub', v_engineer::text, true);
  select t.project_id into v_joined from public.accept_project_invitation(v_inv) t;
  if v_joined <> v_p_one then raise exception 'fixture: the engineer did not join'; end if;

  perform set_config('request.jwt.claim.sub', v_owner::text, true);
  select t.id into v_reg_a from public.register_project_worker(
    v_p_one, v_worker_a, 'Demand worker A') t;
  select t.id into v_reg_b from public.register_project_worker(
    v_p_two, v_worker_b, 'Demand worker B') t;
  if v_reg_a is null or v_reg_b is null then
    raise exception 'fixture: the worker registrations were not created';
  end if;

  perform set_config('oryveta.dm_p_one', v_p_one::text, true);
  perform set_config('oryveta.dm_p_two', v_p_two::text, true);
end
$tenancy$;

reset role;

-- ---------------------------------------------------------------------------
-- Drivers. dm_ask asks the hint as one account and insists on a real boolean;
-- dm_state is an owner-side fingerprint of everything an attempt could touch,
-- including the unexposed lease rows, so "it mutated nothing" is checked
-- against the whole project rather than the columns this file thought to look
-- at; dm_payload, dm_store and dm_chain drive one complete reviewed attempt to
-- awaiting_approval through the real RPCs, as the reviewed Evolve regression
-- does. Everything they create is rolled back with this transaction.
-- ---------------------------------------------------------------------------
create function pg_temp.dm_ask(p_worker uuid, p_project uuid)
returns boolean language plpgsql as $ask$
declare
  v_answer boolean;
begin
  perform set_config('request.jwt.claim.sub', p_worker::text, true);
  v_answer := public.evolve_work_pending(p_project);
  if v_answer is null then
    raise exception 'the demand hint answered null rather than a boolean';
  end if;
  return v_answer;
end
$ask$;

create function pg_temp.dm_state(p_project uuid)
returns text language sql security definer as $state$
  select coalesce(string_agg(line, E'\n' order by line), '') from (
    select 'item:' || w.id::text || ':' || w.status || ':' || w.attempts::text
           || ':' || coalesce(w.error_code,'-') || ':' || w.updated_at::text
           || ':' || coalesce(w.cancel_requested_at::text,'-') as line
      from public.work_items w where w.project_id = p_project
    union all
    select 'run:' || r.id::text || ':' || r.status || ':' || r.phase
           || ':' || coalesce(r.error_code,'-') || ':' || r.lease_expires_at::text
           || ':' || coalesce(r.finished_at::text,'-') || ':' || r.heartbeat_at::text
      from public.factory_runs r where r.project_id = p_project
    union all
    select 'event:' || e.id::text || ':' || e.kind || ':' || coalesce(e.phase,'-')
           || ':' || e.detail
      from public.factory_run_events e where e.project_id = p_project
    union all
    -- The lease token itself is never read into a comparison value; its
    -- existence is what must not change.
    select 'lease:' || l.run_id::text
      from private.factory_run_leases l
      join public.factory_runs r on r.id = l.run_id
     where r.project_id = p_project
  ) t
$state$;

create function pg_temp.dm_payload(
  p_source text, p_config text, p_digest text, p_artifact jsonb, p_evidence jsonb)
returns jsonb language sql immutable as $payload$
  select jsonb_build_object(
    'schema_version', 1,
    'source_sha256', p_source,
    'config_sha256', p_config,
    'artifact_sha256', p_digest,
    'artifact', p_artifact,
    'review', jsonb_build_object(
      'verdict', 'pass',
      'summary', 'reviewed against the recorded evidence of this attempt',
      'evidence_ids', p_evidence,
      'findings', '[]'::jsonb,
      'reviewer_model', 'qwen3:8b',
      'reviewer_digest', repeat('b', 64)))
$payload$;

create function pg_temp.dm_store(
  p_run uuid, p_kind text, p_sha text, p_bytes integer, p_owner uuid)
returns void language plpgsql security definer as $store$
begin
  insert into storage.objects(bucket_id, name, owner, metadata)
  values ('evolve-artifacts', p_run::text || '/' || p_kind || '/' || p_sha, p_owner,
          jsonb_build_object('size', p_bytes, 'mimetype', 'application/octet-stream'));
end
$store$;

create function pg_temp.dm_chain(
  p_project uuid, p_worker uuid, p_source_digest text, p_config text,
  p_candidate text, p_patch text)
returns uuid language plpgsql as $chain$
declare
  v_claim record;
  v_beat record;
  v_finish record;
  v_source text := right(p_source_digest, 64);
  v_goal text;
  v_run uuid;
  v_token uuid;
begin
  perform set_config('request.jwt.claim.sub', p_worker::text, true);
  select * into v_claim from public.claim_evolve_work(p_project, 300) t;
  if v_claim.run_id is null then
    raise exception 'chain: no queued Evolve work was handed out';
  end if;
  v_run := v_claim.run_id;
  v_token := v_claim.lease_token;
  v_goal := v_claim.goal;
  select * into v_beat from public.heartbeat_evolve_run(
    v_run, v_token, 'fetching_source', 'github.com/octocat/Hello-World',
    repeat('f', 40), p_source_digest, 300) t;
  if not v_beat.lease_valid then
    raise exception 'chain: the snapshot heartbeat was refused (%)', v_beat.reason;
  end if;
  -- The archive and its patch exist as bytes before any stage describes them.
  perform pg_temp.dm_store(v_run, 'candidate', p_candidate, 4096, p_worker);
  perform pg_temp.dm_store(v_run, 'patch', p_patch, 512, p_worker);
  perform 1 from public.register_evolve_artifact(
    v_run, v_token, 'candidate', p_candidate, 4096) t;
  perform 1 from public.register_evolve_artifact(
    v_run, v_token, 'patch', p_patch, 512) t;

  perform 1 from public.record_evolve_stage(v_run, v_token, 'requirements',
    pg_temp.dm_payload(v_source, p_config, repeat('1', 64),
      jsonb_build_object(
        'goal', v_goal,
        'acceptance_criteria', jsonb_build_array('the documented behaviour is preserved'),
        'constraints', jsonb_build_array('no new dependency')),
      jsonb_build_array('stage:requirements'))) t;
  perform 1 from public.record_evolve_stage(v_run, v_token, 'plan',
    pg_temp.dm_payload(v_source, p_config, repeat('2', 64),
      jsonb_build_object(
        'steps', jsonb_build_array('reproduce the reported behaviour', 'bound the change'),
        'allowed_paths', jsonb_build_array('engine/oryveta_engine'),
        'risks', jsonb_build_array('the fix could widen the public interface')),
      jsonb_build_array('stage:requirements', 'artifact:' || repeat('1', 64)))) t;
  perform 1 from public.record_evolve_stage(v_run, v_token, 'implementation',
    pg_temp.dm_payload(v_source, p_config, p_candidate,
      jsonb_build_object(
        'candidate_sha256', p_candidate,
        'patch_sha256', p_patch,
        'changed_paths', jsonb_build_array('engine/oryveta_engine/patches.py'),
        'summary', 'one bounded change inside the planned paths'),
      jsonb_build_array('artifact:' || p_candidate, 'artifact:' || p_patch))) t;
  perform 1 from public.record_evolve_stage(v_run, v_token, 'verification',
    pg_temp.dm_payload(v_source, p_config, p_candidate,
      jsonb_build_object(
        'candidate_sha256', p_candidate,
        'checks', jsonb_build_array(
          jsonb_build_object('name', 'pytest', 'passed', true),
          jsonb_build_object('name', 'preservation', 'passed', true)),
        'baseline_reproduced', true,
        'preservation_passed', true,
        'verification', 'passed'),
      jsonb_build_array('check:pytest', 'check:preservation'))) t;
  perform 1 from public.record_evolve_stage(v_run, v_token, 'audit',
    pg_temp.dm_payload(v_source, p_config, p_candidate,
      jsonb_build_object(
        'candidate_sha256', p_candidate,
        'required_stages', jsonb_build_array('requirements','plan','implementation',
                                             'verification'),
        'violations', jsonb_build_array(),
        'summary', 'every required stage is present and reviewed'),
      jsonb_build_array('stage:verification', 'check:pytest'))) t;
  perform 1 from public.record_evolve_stage(v_run, v_token, 'learning',
    pg_temp.dm_payload(v_source, p_config, p_candidate,
      jsonb_build_object(
        'candidate_sha256', p_candidate,
        'lessons', jsonb_build_array(
          jsonb_build_object(
            'summary', 'the regression reproduces only with the pinned fixture',
            'applicability', 'this repository at this snapshot',
            'evidence_ids', jsonb_build_array('check:pytest'),
            'counterexamples', jsonb_build_array()))),
      jsonb_build_array('stage:audit'))) t;
  -- Admission for the review phase: six reviewed stages are on record.
  select * into v_beat from public.heartbeat_evolve_run(
    v_run, v_token, 'learning_review', null, null, null, 300) t;
  if not v_beat.lease_valid then
    raise exception 'chain: the learning_review heartbeat was refused (%)', v_beat.reason;
  end if;
  perform 1 from public.record_evolve_stage(v_run, v_token, 'learning_review',
    pg_temp.dm_payload(v_source, p_config, p_candidate,
      jsonb_build_object(
        'candidate_sha256', p_candidate,
        'decisions', jsonb_build_array(
          jsonb_build_object('index', 0, 'verdict', 'pass',
            'reason', 'supported by the recorded checks'))),
      jsonb_build_array('stage:learning'))) t;

  select * into v_finish from public.finish_evolve_run(v_run, v_token) t;
  if not v_finish.accepted or v_finish.reason <> 'ok'
     or v_finish.work_item_status <> 'awaiting_approval' then
    raise exception 'chain: the completed attempt was refused (%)',
      coalesce(v_finish.reason, 'no reason');
  end if;
  return v_run;
end
$chain$;

-- ---------------------------------------------------------------------------
-- 1. Who may ask. The identity gate is the claim's gate, with the claim's
--    messages, so a supervisor handles a refusal from either call the same way.
-- ---------------------------------------------------------------------------
set local role anon;
do $anonymous$
declare
  ok boolean := false;
begin
  begin perform public.evolve_work_pending(gen_random_uuid());
  exception when insufficient_privilege then ok := true; end;
  if not ok then raise exception 'anon can execute the demand hint'; end if;
end
$anonymous$;

reset role;
set local role authenticated;

do $authorization$
declare
  v_owner uuid := '7a111111-1111-4111-8111-111111111111';
  v_stranger uuid := '7c333333-3333-4333-8333-333333333333';
  v_worker_a uuid := '7d444444-4444-4444-8444-444444444444';
  v_worker_b uuid := '7e555555-5555-4555-8555-555555555555';
  v_p_one uuid := current_setting('oryveta.dm_p_one')::uuid;
  v_target record;
  ok boolean;
  v_message text;
begin
  -- No session at all.
  perform set_config('request.jwt.claim.sub', '', true);
  ok := false; v_message := null;
  begin perform public.evolve_work_pending(v_p_one);
  exception when others then ok := true; v_message := sqlerrm; end;
  if not ok or v_message <> 'authentication required' then
    raise exception 'an unauthenticated caller was answered (%)', coalesce(v_message,'no error');
  end if;

  -- An ordinary human account is never a worker, however much authority it
  -- holds over the project: worker demand is not a browser-visible read.
  for v_target in select * from (values (v_owner),(v_stranger)) as t(account) loop
    ok := false; v_message := null;
    begin perform pg_temp.dm_ask(v_target.account, v_p_one);
    exception when others then ok := true; v_message := sqlerrm; end;
    if not ok or v_message <>
       'worker identity is not a provisioned factory worker service identity' then
      raise exception 'a human account was answered a worker demand hint (%)',
        coalesce(v_message,'no error');
    end if;
  end loop;

  -- A designated worker of another project, and the same worker asking about a
  -- project id it has never been registered for, get the one registration
  -- refusal: project ids are not probeable through this call.
  for v_target in
    select * from (values (v_worker_b, v_p_one),
                          (v_worker_a, gen_random_uuid())) as t(account, project)
  loop
    ok := false; v_message := null;
    begin perform pg_temp.dm_ask(v_target.account, v_target.project);
    exception when others then ok := true; v_message := sqlerrm; end;
    if not ok or v_message <> 'worker identity is not registered for this project' then
      raise exception 'an unregistered worker was answered a demand hint (%)',
        coalesce(v_message,'no error');
    end if;
  end loop;
end
$authorization$;

-- ---------------------------------------------------------------------------
-- 2. What counts as demand: a queued request yes, a live attempt no, and only
--    inside the project that holds it.
-- ---------------------------------------------------------------------------
do $queued$
declare
  v_engineer uuid := '7b222222-2222-4222-8222-222222222222';
  v_worker_a uuid := '7d444444-4444-4444-8444-444444444444';
  v_worker_b uuid := '7e555555-5555-4555-8555-555555555555';
  v_p_one uuid := current_setting('oryveta.dm_p_one')::uuid;
  v_p_two uuid := current_setting('oryveta.dm_p_two')::uuid;
  v_item uuid;
  v_claim record;
begin
  if pg_temp.dm_ask(v_worker_a, v_p_one) then
    raise exception 'an idle project reported Evolve demand';
  end if;

  perform set_config('request.jwt.claim.sub', v_engineer::text, true);
  select t.id into v_item from public.submit_evolve_work(
    v_p_one, 'Settle one queued request so a supervisor knows to turn up.', null) t;
  if v_item is null then raise exception 'the queued fixture was not submitted'; end if;

  if not pg_temp.dm_ask(v_worker_a, v_p_one) then
    raise exception 'a queued Evolve request was not reported as demand';
  end if;
  -- The hint is per project, and a worker only ever asks about its own.
  if pg_temp.dm_ask(v_worker_b, v_p_two) then
    raise exception 'a queued request in another project was reported as demand';
  end if;

  -- A live attempt is work in progress, not work to turn up for.
  perform set_config('request.jwt.claim.sub', v_worker_a::text, true);
  select * into v_claim from public.claim_evolve_work(v_p_one, 300) t;
  if v_claim.work_item_id is distinct from v_item then
    raise exception 'the queued request was not the item handed out';
  end if;
  if pg_temp.dm_ask(v_worker_a, v_p_one) then
    raise exception 'a running attempt holding a live lease was reported as demand';
  end if;

  perform set_config('oryveta.dm_item', v_item::text, true);
  perform set_config('oryveta.dm_run', v_claim.run_id::text, true);
end
$queued$;

-- ---------------------------------------------------------------------------
-- 3. An abandoned attempt. The deadline moves into the past of the same wall
--    clock the runtime judges leases on; nothing else is touched.
-- ---------------------------------------------------------------------------
reset role;
do $expire_stage$
declare
  v_run uuid := current_setting('oryveta.dm_run')::uuid;
  n integer;
begin
  update public.factory_runs r
     set lease_expires_at = clock_timestamp() - interval '1 second'
   where r.id = v_run and r.status = 'running';
  get diagnostics n = row_count;
  if n <> 1 then
    raise exception 'the abandoned attempt fixture did not match exactly one running attempt';
  end if;
end
$expire_stage$;

set local role authenticated;
do $expired$
declare
  v_worker_a uuid := '7d444444-4444-4444-8444-444444444444';
  v_p_one uuid := current_setting('oryveta.dm_p_one')::uuid;
  v_item uuid := current_setting('oryveta.dm_item')::uuid;
  v_run uuid := current_setting('oryveta.dm_run')::uuid;
  v_before text;
  v_status text;
  v_claim record;
  v_fail record;
  n integer;
begin
  v_before := pg_temp.dm_state(v_p_one);

  -- A worker died mid-attempt. Its work item still says running, so the queued
  -- scan cannot see it: without this branch the request would be stranded
  -- until some unrelated claim happened to run the reclaim.
  if not pg_temp.dm_ask(v_worker_a, v_p_one) then
    raise exception 'an attempt the server clock had already expired was not reported as demand';
  end if;
  -- Asking repeatedly is still only asking.
  perform pg_temp.dm_ask(v_worker_a, v_p_one);
  perform pg_temp.dm_ask(v_worker_a, v_p_one);

  if pg_temp.dm_state(v_p_one) <> v_before then
    raise exception 'the demand hint mutated project state';
  end if;
  -- Spelled out, because these are the transitions a second claim path would
  -- have taken: the attempt is untouched, the work item is untouched, the
  -- attempt budget is unspent and no event was written.
  select count(*) into n from public.factory_runs r
   where r.id = v_run and r.status = 'running' and r.finished_at is null
     and r.error_code is null;
  if n <> 1 then raise exception 'the demand hint closed the expired attempt itself'; end if;
  select w.status into v_status from public.work_items w where w.id = v_item;
  if v_status <> 'running' then
    raise exception 'the demand hint settled the work item (%)', v_status;
  end if;
  select count(*) into n from public.work_items w
   where w.id = v_item and w.attempts = 1;
  if n <> 1 then raise exception 'the demand hint spent an attempt'; end if;
  -- Exactly the one 'claimed' event the claim wrote, and nothing since.
  select count(*) into n from public.factory_run_events e where e.run_id = v_run;
  if n <> 1 then
    raise exception 'the demand hint wrote run events (% events on the attempt)', n;
  end if;

  -- The claim is still the only thing that reclaims, on the same clock.
  perform set_config('request.jwt.claim.sub', v_worker_a::text, true);
  select * into v_claim from public.claim_evolve_work(v_p_one, 300) t;
  if v_claim.work_item_id is distinct from v_item or v_claim.attempt <> 2 then
    raise exception 'the abandoned attempt was not reclaimed as attempt two';
  end if;
  select count(*) into n from public.factory_runs r
   where r.id = v_run and r.status = 'failed' and r.error_code = 'lease_expired';
  if n <> 1 then raise exception 'the abandoned attempt was not closed as lease_expired'; end if;
  if pg_temp.dm_ask(v_worker_a, v_p_one) then
    raise exception 'the live lease of the reclaimed attempt was reported as demand';
  end if;

  -- And a request that has failed terminally is nobody's work any more.
  select * into v_fail from public.fail_evolve_run(
    v_claim.run_id, v_claim.lease_token, 'process_rejected') t;
  if not v_fail.accepted or v_fail.work_item_status <> 'failed' then
    raise exception 'the reclaimed attempt was not closed terminally (%)',
      coalesce(v_fail.reason, 'no reason');
  end if;
  if pg_temp.dm_ask(v_worker_a, v_p_one) then
    raise exception 'a terminally failed request was reported as demand';
  end if;
end
$expired$;

-- ---------------------------------------------------------------------------
-- 4. A candidate waiting for a human decision is not demand. Its work item is
--    awaiting_approval rather than queued and its attempt has stopped
--    executing, so the deadline on that attempt is meaningless - which is why
--    this section drives a real attempt to awaiting_approval and then pushes
--    its dead deadline into the past. Only the human decision moves it.
-- ---------------------------------------------------------------------------
do $approval_setup$
declare
  v_engineer uuid := '7b222222-2222-4222-8222-222222222222';
  v_worker_a uuid := '7d444444-4444-4444-8444-444444444444';
  v_p_one uuid := current_setting('oryveta.dm_p_one')::uuid;
  v_item uuid;
  v_run uuid;
  v_status text;
begin
  perform set_config('request.jwt.claim.sub', v_engineer::text, true);
  select t.id into v_item from public.submit_evolve_work(
    v_p_one, 'Produce a candidate a human has to decide on.', null) t;
  v_run := pg_temp.dm_chain(v_p_one, v_worker_a, 'sha256:' || repeat('a', 64),
    repeat('9', 64), repeat('c', 64), repeat('d', 64));
  select w.status into v_status from public.work_items w where w.id = v_item;
  if v_status <> 'awaiting_approval' then
    raise exception 'the approval fixture is % rather than awaiting_approval', v_status;
  end if;
  perform set_config('oryveta.dm_run_approval', v_run::text, true);
end
$approval_setup$;

reset role;
do $approval_stage$
declare
  v_run uuid := current_setting('oryveta.dm_run_approval')::uuid;
  n integer;
begin
  update public.factory_runs r
     set lease_expires_at = clock_timestamp() - interval '1 second'
   where r.id = v_run and r.status = 'awaiting_approval';
  get diagnostics n = row_count;
  if n <> 1 then
    raise exception 'the approval fixture did not match exactly one waiting attempt';
  end if;
end
$approval_stage$;

set local role authenticated;
do $approval$
declare
  v_worker_a uuid := '7d444444-4444-4444-8444-444444444444';
  v_p_one uuid := current_setting('oryveta.dm_p_one')::uuid;
begin
  if pg_temp.dm_ask(v_worker_a, v_p_one) then
    raise exception 'a candidate waiting for a human decision was reported as demand';
  end if;
end
$approval$;

-- ---------------------------------------------------------------------------
-- 5. A cancelled request is not demand, exactly as the claim's own scan sees
--    it: a cancellation is the end of the request, not work to turn up for.
-- ---------------------------------------------------------------------------
do $cancelled$
declare
  v_engineer uuid := '7b222222-2222-4222-8222-222222222222';
  v_worker_a uuid := '7d444444-4444-4444-8444-444444444444';
  v_p_one uuid := current_setting('oryveta.dm_p_one')::uuid;
  v_item uuid;
  v_cancel record;
begin
  perform set_config('request.jwt.claim.sub', v_engineer::text, true);
  select t.id into v_item from public.submit_evolve_work(
    v_p_one, 'Cancel this request before any worker turns up.', null) t;
  if not pg_temp.dm_ask(v_worker_a, v_p_one) then
    raise exception 'the cancellation fixture was not reported as demand while queued';
  end if;

  perform set_config('request.jwt.claim.sub', v_engineer::text, true);
  select * into v_cancel from public.cancel_work_item(v_item) t;
  if v_cancel.status <> 'cancelled' then
    raise exception 'the cancellation fixture was not cancelled';
  end if;
  if pg_temp.dm_ask(v_worker_a, v_p_one) then
    raise exception 'a cancelled request was reported as demand';
  end if;
end
$cancelled$;

-- ---------------------------------------------------------------------------
-- 6. Work no worker may run is still demand, and that is the point: the claim
--    that follows settles it terminally and hands out nothing, so no model
--    ever executes and the request does not sit queued forever.
-- ---------------------------------------------------------------------------
do $unauthorized_creator$
declare
  v_owner uuid := '7a111111-1111-4111-8111-111111111111';
  v_engineer uuid := '7b222222-2222-4222-8222-222222222222';
  v_worker_a uuid := '7d444444-4444-4444-8444-444444444444';
  v_p_one uuid := current_setting('oryveta.dm_p_one')::uuid;
  v_item uuid;
  v_status text;
  v_code text;
  n integer;
begin
  perform set_config('request.jwt.claim.sub', v_engineer::text, true);
  select t.id into v_item from public.submit_evolve_work(
    v_p_one, 'Submitted by an account that is about to lose its role.', null) t;

  perform set_config('request.jwt.claim.sub', v_owner::text, true);
  perform public.revoke_project_member(v_p_one, v_engineer);
  -- The engineer's editing role is gone. No client role may evaluate
  -- private.creator_may_run, so the precondition is read where a client can
  -- see it: the membership that granted the role no longer exists, and the
  -- fence below is the behaviour that proves the runtime agrees.
  if exists(select 1 from public.project_memberships m
             where m.project_id = v_p_one and m.user_id = v_engineer) then
    raise exception 'the revoked engineer still holds a project membership';
  end if;

  if not pg_temp.dm_ask(v_worker_a, v_p_one) then
    raise exception 'a queued request whose requester lost their role was hidden from the '
      'supervisor, which would leave it queued forever';
  end if;

  -- The claim fences it and hands out nothing: no attempt, no lease, no model.
  perform set_config('request.jwt.claim.sub', v_worker_a::text, true);
  select count(*) into n from public.claim_evolve_work(v_p_one, 300) t;
  if n <> 0 then raise exception 'an unrunnable request was handed out to a worker'; end if;
  select w.status, w.error_code into v_status, v_code
    from public.work_items w where w.id = v_item;
  if v_status <> 'failed' or v_code <> 'creator_unauthorized' then
    raise exception 'the unrunnable request was not fenced terminally (% / %)',
      v_status, coalesce(v_code,'-');
  end if;
  select count(*) into n from public.factory_runs r where r.work_item_id = v_item;
  if n <> 0 then raise exception 'an unrunnable request produced an attempt'; end if;
  if pg_temp.dm_ask(v_worker_a, v_p_one) then
    raise exception 'a fenced request was still reported as demand';
  end if;
end
$unauthorized_creator$;

-- ---------------------------------------------------------------------------
-- 7. Revocation takes effect on the hint too: a revoked registration can no
--    longer even ask whether there is work, and re-registering restores it.
-- ---------------------------------------------------------------------------
do $revocation$
declare
  v_owner uuid := '7a111111-1111-4111-8111-111111111111';
  v_worker_a uuid := '7d444444-4444-4444-8444-444444444444';
  v_p_one uuid := current_setting('oryveta.dm_p_one')::uuid;
  ok boolean;
  v_message text;
begin
  perform set_config('request.jwt.claim.sub', v_owner::text, true);
  perform 1 from public.revoke_project_worker(v_p_one, v_worker_a) t;

  ok := false; v_message := null;
  begin perform pg_temp.dm_ask(v_worker_a, v_p_one);
  exception when others then ok := true; v_message := sqlerrm; end;
  if not ok or v_message <> 'worker identity is not registered for this project' then
    raise exception 'a revoked worker could still ask for demand (%)',
      coalesce(v_message,'no error');
  end if;

  perform set_config('request.jwt.claim.sub', v_owner::text, true);
  perform 1 from public.register_project_worker(v_p_one, v_worker_a, 'Demand worker A') t;
  -- Re-registered, and the project really is idle: every request above was
  -- settled by a claim, a cancellation, a decision or a fence.
  if pg_temp.dm_ask(v_worker_a, v_p_one) then
    raise exception 'the re-registered worker was reported demand in a settled project';
  end if;
end
$revocation$;

reset role;

rollback;
