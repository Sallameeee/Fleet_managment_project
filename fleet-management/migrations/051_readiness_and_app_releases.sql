-- 051: phone readiness (driver app) + in-app updates (app releases).
--
-- device_readiness   ONE row per driver: the latest "phone readiness check" the
--                    driver app reported (items, phone model, Android and app
--                    version). Org-scoped; staff (owner/manager) may read their
--                    own org's rows. Written only by the backend (service role).
-- app_releases       PLATFORM-level driver-app releases (super admin only). The APK
--                    lives in the private Storage bucket `app-releases`, split in
--                    <= 40 MB parts (this project rejects objects > 50 MB); `parts`
--                    lists them in order with their own size + SHA-256. `sha256` /
--                    `size_bytes` are those of the WHOLE APK (the app verifies it).
-- app_update_events  What the app did with an offered update (offered, downloaded,
--                    install_started, installed, failed + reason). Org-scoped.
--
-- Only NEW objects; no existing table is altered. Idempotent; safe to run twice.

create table if not exists device_readiness (
    driver_id       uuid primary key references profiles(id) on delete cascade,
    org_id          uuid not null references organizations(id) on delete cascade,
    checked_at      timestamptz not null,
    ready           boolean not null default false,
    blocking_count  integer not null default 0,
    warning_count   integer not null default 0,
    items           jsonb not null default '[]'::jsonb,
    context         text not null default 'menu'
                    check (context in ('pre_trip', 'menu', 'trip', 'launch')),
    trip_id         uuid references trips(id) on delete set null,
    manufacturer    text check (manufacturer is null or char_length(manufacturer) <= 64),
    phone_model     text check (phone_model is null or char_length(phone_model) <= 96),
    android_version text check (android_version is null or char_length(android_version) <= 32),
    sdk_int         integer,
    app_version     text check (app_version is null or char_length(app_version) <= 32),
    app_build       integer,
    updated_at      timestamptz not null default now()
);

create index if not exists idx_device_readiness_org on device_readiness (org_id);

alter table device_readiness enable row level security;

drop policy if exists device_readiness_staff_read on device_readiness;
create policy device_readiness_staff_read on device_readiness for select
    using (
        exists (
            select 1 from profiles p
            where p.id = auth.uid()
              and p.org_id = device_readiness.org_id
              and p.role::text in ('owner', 'manager')
        )
    );

create table if not exists app_releases (
    id                  uuid primary key default gen_random_uuid(),
    platform            text not null default 'android' check (platform in ('android')),
    package_name        text not null check (char_length(package_name) <= 128),
    version             text not null check (char_length(version) between 1 and 32),
    build_number        integer not null check (build_number > 0),
    min_supported_build integer not null default 0 check (min_supported_build >= 0),
    mandatory           boolean not null default false,
    notes_ar            text not null default '' check (char_length(notes_ar) <= 2000),
    notes_en            text not null default '' check (char_length(notes_en) <= 2000),
    apk_path            text not null check (char_length(apk_path) <= 256),
    parts               jsonb not null default '[]'::jsonb,
    sha256              text not null check (sha256 ~ '^[0-9a-f]{64}$'),
    size_bytes          bigint not null check (size_bytes > 0),
    signer_sha256       text check (signer_sha256 is null or signer_sha256 ~ '^[0-9a-f]{64}$'),
    status              text not null default 'draft' check (status in ('draft', 'published')),
    published_at        timestamptz,
    created_at          timestamptz not null default now(),
    created_by          uuid,
    unique (platform, build_number)
);

create index if not exists idx_app_releases_published on app_releases (platform, status, build_number desc);

-- Platform data: no org user ever reads it directly (the backend serves the
-- latest published release to signed-in app users). RLS on, no policy.
alter table app_releases enable row level security;

create table if not exists app_update_events (
    id           bigserial primary key,
    user_id      uuid not null references profiles(id) on delete cascade,
    org_id       uuid references organizations(id) on delete cascade,
    release_id   uuid references app_releases(id) on delete set null,
    from_build   integer,
    to_build     integer,
    event        text not null check (event in ('offered', 'later', 'download_started', 'downloaded',
                                                 'verify_failed', 'install_started', 'installed', 'failed')),
    reason       text check (reason is null or char_length(reason) <= 300),
    occurred_at  timestamptz not null,
    created_at   timestamptz not null default now()
);

create index if not exists idx_app_update_events_release on app_update_events (release_id, created_at);
create index if not exists idx_app_update_events_org on app_update_events (org_id, created_at);

alter table app_update_events enable row level security;

drop policy if exists app_update_events_staff_read on app_update_events;
create policy app_update_events_staff_read on app_update_events for select
    using (
        exists (
            select 1 from profiles p
            where p.id = auth.uid()
              and p.org_id = app_update_events.org_id
              and p.role::text in ('owner', 'manager')
        )
    );

-- Private bucket for the APK parts (signed URLs only). 45 MB per object
-- (<= the project's 50 MB global limit).
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('app-releases', 'app-releases', false, 47185920, array['application/octet-stream', 'application/vnd.android.package-archive'])
on conflict (id) do update
    set public = false,
        file_size_limit = excluded.file_size_limit,
        allowed_mime_types = excluded.allowed_mime_types;

comment on table device_readiness is
  'Driver phone readiness (latest check per driver). Shown in the dashboard driver profile + drivers list.';
comment on table app_releases is
  'Driver app releases (platform level, super admin only). APK parts in Storage bucket app-releases.';
comment on table app_update_events is
  'In-app update outcomes reported by the app (offered / downloaded / installed / failed + reason).';
