# Float 迁站前检查｜d0104ef7

**建议先迁网页和 API，保留现有 Supabase。** 账号、邀请码都不用重新发放。前提是新服务仍用同一个站点数据库、保留现有账号模式，且原站实际部署与本次核到的代码一致。此包没有迁移任何数据，没有访问真实服务或部署站点。

## 先分清三个地方

1. **原站托管（据用户历史为 Vercel，实际项目和版本待核）**：仓库是 Next.js，锁文件版本 15.5.28，主分支有 69 条 app/api 路由。不能只搬静态文件。项目的 npm run build 还生成两套云函数分发文件并做后处理；npm start 调用 scripts/local-next-server.mjs --prod，默认 127.0.0.1:3001，不是直接把 Node 对公网开放。
2. **站点 Supabase 与可选的个人 Supabase**：前者通过 PostgREST 维护 app_users、app_sessions、activation_codes，不是直接把 Supabase Auth 导出来就能替代。后者可存放个人云备份、推送与其他数据，不一定跟站点是同一项目。当前网页的自动部署依赖 Supabase 托管管理接口、项目地址、Storage、Realtime、Edge Functions 与定时调度等。仓库包含 7 个函数入口，不代表线上已全部部署。第一阶段不改库、不重建项目、不新建定时任务。
3. **各设备自己的数据**：lib/chat-db.ts、lib/kv-db.ts 用 IndexedDB。账号能登录不等于聊天全在云端。协议、主机、端口任何一个变了就是新来源；浏览器与 APK WebView 也未必共享存储。安卓入口在编译时由 SHELL_SITE_URL 写入 BuildConfig.SITE_URL。

## 迁移前的硬条件

- [ ] 核实实际部署的仓库、提交号、访问网址、是否拥有可保留的自定义域名；核对安卓安装包实际指向的网址。若只有 *.vercel.app，不能当作可迁移域名。未确认前不动 DNS、旧站或 APK。
- [ ] 本方案只适用于原有**账号模式**。不要因换服务器开启 NEXT_PUBLIC_SELF_HOSTED_MODE。构建期和运行期都明确设为 false。当前代码中 1、true、yes、on（忽略空格、大小写）会让中间件放行并以 local_user 作为统一身份。若原站本来是单用户模式，先确认使用模型，不要擅改。即使要推送也不要因此切换身份模式。
- [ ] 只由持有者在受控环境核对站点 Supabase 地址与服务端密钥、登录门禁签名配置，以及联机需要的匿名公开密钥。服务端密钥绝不放进 NEXT_PUBLIC_*、APK、仓库、聊天或日志。独立个人云涉及设备端敏感配置，严禁把站点管理密钥复用到个人设备。备份当作敏感文件离线保存。
- [ ] 核对 app_register_account 存在及权限，确认旧账号 ID、密码哈希和邀请码用量/有效期不变。旧账号登录不要求再次填码。RPC 缺失时当前登录代码会回退到分步注册；应暂停切换，不能把“可以注册”当作原子性证明。会话查询 app_get_current_account 有兼容读取路径。
- [ ] 先在浏览器、APK 各自的旧入口保留离线备份；在隔离副本验证聊天、角色、记忆、图片及小剧场等必要数据可恢复，确认数量与抽样。验证前不卸载、不清缓存、不覆盖旧数据。若必须换网址，先验导入、重登录、APK 同签名升级与推送重订阅，再考虑切换。
- [ ] 经授权后，在隔离环境按锁文件构建，用合成账号及测试库验匿名拒绝、旧用户登录、剩一次邀请码并发仅一次成功、改密、会话失效、备份恢复与推送仅送一次。用 HTTPS 反向代理，覆写不可信转发头；鉴权接口不共享缓存。实测 ARM64 构建和资源开销，核实原项目没有重复调度。
- [ ] 保留原站与可回切路径。发现假登录、记录缺失、同一条推送重复、跨账号可见或激活码计数不一致，即停止切换。若新来源已写入数据，先冻结并对账；不要简单覆盖。没有授权，不切站。

## 离线复测

需要已准备好的原版 LF 源码和 Node 24；无需 npm install，不需要 .env。脚本只读 13 个固定文件，先比对其 Git blob ID，再运行这些原始路由和入口代码。不扫描用户目录，不开端口。与基线不同会在运行前停止，不要强行改指纹。

    node --experimental-vm-modules float-preflight.mjs /path/to/doremy.float.phone

evidence.json 是此次 Node 24、x64 的结果。18 项包含 1 组源码指纹检查。实际执行的是原始 TypeScript 路由、中间件、密码哈希、签名和会话逻辑；NextResponse、HTTP 监听、Supabase REST 与 RPC 由合成适配器提供，所有身份、口令、会话、激活码均为运行时测试值。缺 RPC 项只验证会走旧路径，不表示该路径合格。通过不等于 Next.js 已构建、数据库事务已实测、APK 可升级、已有用户数据可恢复或生产已经上线。

## 后续演练

- [实际恢复后的独立清单](../../tools/float-self-hosting/RESTORE-MATERIALIZED.zh-CN.md)：真实临时 PostgreSQL 和独立对象副本，验证同数改内容、改一个字节、重命名和缺整桶都被拒绝。
- [回切三方对账](../../tools/float-self-hosting/CUTBACK-INVENTORY.zh-CN.md)：冻结基线、旧端和新端分开核对，遇不明修改或删除先保全数据，不回填或切站。

- [HTTPS 与会话隔离](../../tools/float-self-hosting/HTTPS-REHEARSAL.zh-CN.md)：临时证书验证、两个本地主机名的真实 Chromium 登录隔离及不缓存会话。
- [备份还原对账](../../tools/float-self-hosting/RESTORE-INVENTORY.zh-CN.md)：先固定迁移范围，再独立比较源和恢复的清单；不能拿两个都缺表/文件的清单当成通过。

- [旧账号与邀请码恢复](../../tools/float-self-hosting/ACCOUNT-RESTORE.zh-CN.md)：真实临时 PostgreSQL 上以合成数据验证恢复、并发与账号注册权限；不是现场迁移。

- [账号模式打包演练](../../tools/float-self-hosting/README.zh-CN.md)：本机可重建，监听回环，模拟后端不可用时登录拒绝。依赖 Next.js 安全补丁版，未访问线上。
- [托管服务边界](./service-boundaries.zh-CN.md)：旧账号恢复、网页/API 搬迁、整体退出托管分开验收。

- [自托管启动演练](./startup-rehearsal.zh-CN.md)：原版构建、实际本机服务、旧账号模拟登录及进程重启。
- [备份与回退演练](./backup-rehearsal.zh-CN.md)：本地 ZIP 检查、隔离恢复及切换失败的处理。

## 代码与依据

- [固定源码](https://github.com/3418943/doremy.float.phone/tree/d0104ef79e73a5dff29844f76f28aae038b41590)：package.json；scripts/local-next-server.mjs:37–46；lib/self-hosting.ts:1–5；middleware.ts:58–82；lib/server/account-auth.ts:42–61；app/api/auth/login/route.ts:64–100；docs/account-supabase.sql:63–115。
- 个人云与安卓：lib/personal-push-cloud.ts:130–145；lib/cloud-backup/storage-client.ts；app/api/push/deploy-personal/route.ts；docs/personal-push-supabase.sql:416–432；android-shell/app/build.gradle:9,46；MainActivity.kt:76,1320。
- [Next.js 自托管与构建期变量](https://nextjs.org/docs/app/guides/self-hosting) · [IndexedDB 同源限制](https://developer.mozilla.org/en-US/docs/Web/API/IndexedDB_API) · [Supabase 整库迁移边界及 Storage 需单独传输](https://supabase.com/docs/guides/self-hosting/restore-from-platform)。
