# Float 从 Vercel 到自托管：哪些依赖会跟着移动

本表只记录固定源码 `d0104ef79e73a5dff29844f76f28aae038b41590` 显示的边界，不声称这些能力在原站都启用。准备这个部署包不需要读取用户的真实账号、站点数据或密钥。

| 能力 | 第一阶段：只迁网页/API | 后续退出托管要验什么 |
|---|---|---|
| Next.js 网页、API、静态资源 | 使用原版生产入口，在隔离实例验页面和合成账号。反代与正式 DNS 不在此包范围。 | ARM64 构建/运行、实际内存余量、HTTPS、重启、出站和回退。 |
| 账号、邀请码、会话 | 保留现有站点 Supabase 与账号模式。确认旧库可用后再用旧账号验一次。不以新注册或本地 `local_user` 代替。 | 独立核对 `app_users`、`app_sessions`、`activation_codes` 及注册 RPC；保留账号 ID、哈希、邀请码状态。会话不迁则提前明确要重登。GoTrue 只对已确认使用它的项目验，不能替代站点账号。 |
| 联机/Realtime | `/api/online/config` 用服务端的 Supabase URL 向浏览器提供连接地址。使用浏览器可访问的 HTTPS 地址和公开配置；不把服务角色密钥放进浏览器。 | 不能把内部容器地址当作浏览器入口。转用自建网关时分别验证浏览器的 WebSocket、发布范围与 RLS、服务器访问和权限隔离。 |
| 特调和对象文件 | 保留特调的现有独立配置，不把它合并进主库。 | 单独核对五张表、列表 RPC 和对象文件；只迁 SQL 不会把文件一并搬过去。验证旧图片链接和数量、哈希。 |
| 个人备份、推送和日程 | 保留既有个人云，关闭试跑实例会触发的真实消息和定时副作用。Android 壳的任务路径不同于浏览器个人云，尤其不能只测其中一个。 | 仓库里的个人云自动部署请求 `api.supabase.com`；官方自托管没有该托管管理 API。需要独立的配置/部署路径，核对备份桶、Edge Functions、Cron、浏览器推送、Android Realtime。不能换个 URL 就算完整替代。 |
| 浏览器与 Android 本地数据 | 同一账号不等于同一 WebView 存储。保留旧地址与 APK；换地址先做隔离导入。 | 先验包名、签名、版本升级，再验不同来源的导入、重启、记录与图片；两条分别签收。不卸载旧包排错。 |

## 三个结果，不互相替代

1. **旧账号恢复**：先核实旧站实际连接的项目是否可用、可恢复、可导出。HTTP 526 是证书校验类错误，单凭它不能判断项目休眠或数据丢失；网页/API 换服务器也不会修复不可用的旧数据库。
2. **自托管网页与 API**：用合成账号证明服务可从新环境独立构建和运行，再经单独批准核验真实登录、受控访问与回切。登录页出现不代表后端可达。
3. **完全退出托管**：对实际用的项目逐个验证授权、数据、对象文件和后台任务。正式写入切换前必须证明旧端能真实停写、对账通过；新端有写入后不能简单回切丢弃增量。任何一项未验，不宣布可停旧服务。

源码：[账号 SQL](../account-supabase.sql)、[服务端数据库配置](../../lib/server/supabase-rest.ts)、[联机运行时配置](../../app/api/online/config/route.ts)、[特调独立数据库](../../lib/server/mixology-supabase.ts)、[个人云部署入口](../../app/api/push/deploy-personal/route.ts)、[个人云与 APK 请求分流](../../lib/personal-push-cloud.ts)、[日程边界](../cloud-life-scheduler.md)。官方：[Cloudflare 526](https://developers.cloudflare.com/support/troubleshooting/http-status-codes/cloudflare-5xx-errors/error-526/)、[Supabase 自托管功能差异](https://supabase.com/docs/guides/self-hosting)、[托管库恢复至自托管](https://supabase.com/docs/guides/self-hosting/restore-from-platform)。
