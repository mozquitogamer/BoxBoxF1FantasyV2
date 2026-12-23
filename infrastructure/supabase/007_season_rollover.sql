-- Allow round numbers above 24.
--
-- Internal round numbers keep cancelled races, so 2026 ended at round 25 and
-- members could not save a team for Abu Dhabi. This raises every round limit
-- to 30, matching MAX_ROUND in web/lib/season.js. It changes no rows and is
-- safe to rerun.

begin;

alter table public.f1_team_snapshots drop constraint if exists f1_team_snapshots_round_check;
alter table public.f1_team_snapshots add constraint f1_team_snapshots_round_check
    check (round between 1 and 30);

alter table public.saved_team_history drop constraint if exists saved_team_history_round_check;
alter table public.saved_team_history add constraint saved_team_history_round_check
    check (round between 1 and 30);

alter table public.member_chips drop constraint if exists member_chips_used_round_check;
alter table public.member_chips drop constraint if exists member_chips_status_round_check;
alter table public.member_chips add constraint member_chips_status_round_check
    check ((status = 'used' and (used_round is null or used_round between 1 and 30)) or (status <> 'used' and used_round is null));

-- Patch the stored function in place, as migration 006 does, so its other
-- validation stays exactly as deployed.
do $$
declare
    v_definition text;
begin
    select pg_get_functiondef(
        'public.save_member_team_v2(smallint, text, text, numeric, numeric, numeric, smallint, jsonb, jsonb, smallint, smallint, boolean)'::regprocedure
    )
    into v_definition;

    execute replace(v_definition, 'between 1 and 24', 'between 1 and 30');
end;
$$;

do $$
begin
    if position('between 1 and 24' in pg_get_functiondef(
        'public.save_member_team_v2(smallint, text, text, numeric, numeric, numeric, smallint, jsonb, jsonb, smallint, smallint, boolean)'::regprocedure
    )) > 0 then
        raise exception 'save_member_team_v2 still rejects rounds above 24.';
    end if;
end;
$$;

commit;
