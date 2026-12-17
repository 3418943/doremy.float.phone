# Float：账号备份还原与注册权限离线验收

本次只演练**合成账号**。用真正的 PostgreSQL 17.12、`pg_dump` 和 `pg_restore`，不连接 Supabase、Osaka、现网或任何已有数据库。备份、随机密码、会话和邀请码只存在于私有临时目录，进程停止后删除；输出只有检查项目和状态。不要把演练结果视作旧账号上线验收。

## 复现

在普通账号下准备 Linux、Node 24（已测 24.24.0）、同一发行版的 PostgreSQL 17 一套工具。无需安装或启动系统数据库服务。以下命令从含演练文件、已应用权限修正的 Git 检出根目录执行，修改 `PG_BIN` 为包含 `initdb`、`pg_ctl`、`psql`、`pg_dump` 和 `pg_restore` 的绝对路径：

```bash
env -i PATH="$(dirname "$(command -v node)"):/usr/bin:/bin" \
  PG_BIN=/usr/lib/postgresql/17/bin \
  node --disable-warning=MODULE_TYPELESS_PACKAGE_JSON \
  tools/float-self-hosting/test-account-restore.mjs "$PWD"
```

若使用自带的官方 PostgreSQL 解压包，可另外显式传入 `PG_SHARE`（含 `postgres.bki` 的目录）和 `LD_LIBRARY_PATH`（可信运行库）。本轮使用 Debian 官方 [server](https://packages.debian.org/trixie/amd64/postgresql-17/download)、[client](https://packages.debian.org/trixie/amd64/postgresql-client-17/download) 和 [libpq](https://packages.debian.org/trixie/amd64/libpq5/download) 的 amd64 17.12-0+deb13u1 同系列包，运行前比对官方 SHA-256，仅解压未安装。脚本自行初始化一次性实例，仅绑定随机 127.0.0.1 端口，不接收数据库地址，使用随机 SCRAM 口令；环境里的现有 PG 配置与账号不会传给子进程。

演练的旧输入对应 [Float #2 输入版本](https://github.com/3418943/doremy.float.phone/tree/842fd7f5935af0a7a007954407ccced62806c606)。若想复核迁移而非仅复核新安装，把上面命令最后的 `"$PWD"` 改成 `"/path/to/old-checkout" "$PWD"`：旧检出作为备份来源，当前检出作为修正 DDL。旧检出单独作为参数时 7 组功能演练能成功，但 `aclGate=blocked`（退出 3）；修正通过时退出 0。源码、两份 SQL 和模块都有固定 SHA-256。其他版本应该先核对差异和测试范围，不要绕过校验。

## 结果与边界

- 全量转储、恢复、重复应用 SQL 前后，旧账号 ID 与哈希、邀请码配额/用量/状态、会话记录逐字段相同。使用项目原有哈希与验证函数，合成旧密码通过、不同密码拒绝；不是 Supabase HTTP 登录测试。服务角色复验当前会话 RPC，活跃合成会话可读、过期会话无结果。真实迁移应单独决定是否保留会话，不能把本试验当成继续信任旧会话的依据。
- 已授权的服务角色并发注册：8 个独立连接确认均在行锁上等待再释放，同一张单次码最终仅 1 个新账号和 1 次消耗；重名、主键冲突、过期和停用的正常错误均不扣码。此结论只覆盖存在且可调用该 RPC 的路径，**不覆盖 RPC 缺失时应用的旧回退**。上线前应把有权访问及正常调用该 RPC 作为硬门槛。
- `account-supabase.sql` 和 `supabase-all-in-one.sql` 中的**账号段**一致；两种账号段 DDL 都可在外层事务回滚。真实查询只读 PostgreSQL 权限目录；未以非授权角色调用注册。原始定义依赖默认函数授权，回环环境的默认设置下收口未通过。修正原子撤销 PUBLIC、anon、authenticated，授权服务角色，且函数只使用固定可信搜索路径和显式表名。它不撤销现网可能已有的额外自定义角色授权或角色继承，不能据本结果推定现网权限。真实接入还需单独审查角色、授权、RLS 与 PostgREST 接口。
- 这不是全站 schema 初始化验证，也没有测试 Supabase 服务、浏览器 Realtime、云端写入、真实账号、APK、生产升级、正式回滚或 ARM64。此处不会建议在现网执行 SQL。

参考：[PostgreSQL 函数权限与安全定义](https://www.postgresql.org/docs/17/sql-createfunction.html)、[Supabase 函数执行权限](https://supabase.com/docs/guides/database/functions)。
