-- 可选的私有云目录。仅在已授权的独立 Supabase 项目中用 SQL Editor 执行一次。
-- 需启用 Data API 并开放 public 架构给 PostgREST。密钥只配置在后端环境中。
-- 目录初始为空。重跑不会改写目录或图片，不会把已有的公开桶直接改成私有桶。
begin;

create table if not exists public.envfigure_catalog (
    id smallint primary key check (id = 1),
    version bigint not null check (version > 0),
    data jsonb not null check (jsonb_typeof(data) = 'object')
);
alter table public.envfigure_catalog enable row level security;
revoke all privileges on public.envfigure_catalog from public, anon, authenticated;
grant select, insert, update on public.envfigure_catalog to service_role;

insert into storage.buckets (id, name, public, allowed_mime_types)
values ('envfigure-private', 'envfigure-private', false, array['image/webp']::text[])
on conflict do nothing;

do $init$
begin
    if not exists (
        select 1 from storage.buckets
        where id = 'envfigure-private' and name = 'envfigure-private' and public is false
    ) then
        raise exception '目标存储桶存在命名冲突或处于公开状态，已中止初始化。';
    end if;

    -- 即使项目还有其他宽泛的允许策略，浏览器角色也无法读取或写入此桶的图片。
    if not exists (
        select 1 from pg_policies where schemaname = 'storage' and tablename = 'objects'
        and policyname = 'envfigure_private_objects'
    ) then
        create policy envfigure_private_objects on storage.objects
            as restrictive for all to anon, authenticated
            using (bucket_id <> 'envfigure-private')
            with check (bucket_id <> 'envfigure-private');
    end if;
end;
$init$;

notify pgrst, 'reload schema';
commit;
