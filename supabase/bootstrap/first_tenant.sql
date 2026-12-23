-- The first tenant and the two people who use it (docs/production-activation.md §4).
-- Not a migration: run it once by hand, after both people signed up and confirmed their email addresses.
--
--   psql -X "$DSN" -v tenant_id=tenant_1 -v tenant_name='Agency' \
--     -v owner_id=<auth user uuid> -v reviewer_id=<auth user uuid> -f supabase/bootstrap/first_tenant.sql
--
-- Two different people are required because nobody may approve a run they started. Both may use every project of
-- this tenant ('*'), and no other tenant: the owner creates the first project in the app, and a narrower scope
-- would refuse that. Re-running with the same values changes nothing. An existing membership is never altered: a
-- conflict stops the script and rolls everything back.
\set ON_ERROR_STOP on
begin;
select set_config('amc_bootstrap.tenant_id', :'tenant_id', true),
       set_config('amc_bootstrap.owner_id', :'owner_id', true),
       set_config('amc_bootstrap.reviewer_id', :'reviewer_id', true) \g /dev/null

do $$
declare
  owner_id uuid := current_setting('amc_bootstrap.owner_id')::uuid;
  reviewer_id uuid := current_setting('amc_bootstrap.reviewer_id')::uuid;
  person uuid;
begin
  if trim(current_setting('amc_bootstrap.tenant_id')) = '' then
    raise exception 'tenant_id must not be empty';
  end if;
  if owner_id = reviewer_id then
    raise exception 'owner and reviewer must be two different people';
  end if;
  foreach person in array array[owner_id, reviewer_id] loop
    -- Read through jsonb so a users table without the column refuses instead of failing to parse.
    if not exists (select 1 from auth.users u
                    where u.id = person and to_jsonb(u) ->> 'email_confirmed_at' is not null) then
      raise exception 'user % does not exist or has not confirmed their email address', person;
    end if;
  end loop;
end
$$;

insert into amc.tenants (tenant_id, name) values (:'tenant_id', :'tenant_name') on conflict do nothing;
insert into amc.tenant_memberships (tenant_id, user_id, role, allowed_project_ids, active) values
  (:'tenant_id', :'owner_id'::uuid, 'owner', array['*'], true),
  (:'tenant_id', :'reviewer_id'::uuid, 'reviewer', array['*'], true)
  on conflict do nothing;

do $$
begin
  if (select count(*) from amc.tenant_memberships m
       where m.tenant_id = current_setting('amc_bootstrap.tenant_id') and m.active and '*' = any (m.allowed_project_ids)
         and (m.user_id, m.role) in ((current_setting('amc_bootstrap.owner_id')::uuid, 'owner'),
                                     (current_setting('amc_bootstrap.reviewer_id')::uuid, 'reviewer'))) <> 2 then
    raise exception 'a membership already exists with a different role, scope or status; change it deliberately';
  end if;
end
$$;
commit;

select m.user_id, m.role, m.allowed_project_ids, m.active from amc.tenant_memberships m
 where m.tenant_id = :'tenant_id' order by m.role;
