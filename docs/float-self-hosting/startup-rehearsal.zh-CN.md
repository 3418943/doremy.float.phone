# Float 自托管启动演练

在固定应用源码 `d0104ef79e73a5dff29844f76f28aae038b41590`（草稿 #2 原始头 `a0f3abb` 只新增文档和预检文件）上，用干净副本安装锁定依赖并执行仓库原来的 `npm run build`，未关掉类型检查。Node 24.24.0 / npm 11.21.3 / Linux x64 / Next.js 15.5.28。构建通过，77/77 静态页面生成，路由表含 69 条 API。仓库的构建配置原本跳过 lint，本次也没有独立运行 lint。

## 重跑

仅在已检阅的临时副本运行，不复制真实配置、使用者数据或代理凭据。仓库根目录执行：

```sh
npm ci --ignore-scripts --no-audit --no-fund
NEXT_PUBLIC_SELF_HOSTED_MODE=false NEXT_TELEMETRY_DISABLED=1 NODE_OPTIONS=--max-old-space-size=6144 npm run build
node docs/float-self-hosting/float-http-rehearsal.mjs
```

构建需要访问锁文件指定的 npm 包仓库来安装依赖，运行脚本不需要联网。以上 6 GiB 是构建时 Node 堆的上限，不是测得的最低内存。脚本不是执行不可信项目代码的安全沙箱；只使用本 PR 所述的已核副本。脚本启动仓库实际的 `local-next-server.mjs --prod`，用两个自动选择的本机回环端口，把 Supabase REST 替换成内存合成服务；不接实际的注册、邮箱或推送。测试完成即关闭服务。

## 11 项 HTTP 检查通过

| 检查 | 结果 |
|---|---|
| 干净副本、账号模式、固定启动入口 | 通过 |
| 没配置数据库时正常返回 503，不冒充成功 | 通过 |
| 实际生产入口开始监听 | 通过 |
| 首页与实际构建的 JS / CSS 可取回 | 通过 |
| 未登录访问受保护配置被拒，不可共享缓存 | 通过 |
| 合成旧账号不填邀请码也能登录；Cookie 标志符合本次检查 | 通过 |
| 登录后只返回公开配置，不返回测试服务密钥 | 通过 |
| 重启网站进程，测试数据库里保留的旧会话仍可使用 | 通过 |
| 只有旧会话 Cookie 时先拒绝，刷新门禁 Cookie 后可用 | 通过 |
| 登出撤销合成会话，旧 Cookie 再用被拒 | 通过 |
| 合成后端未收到预期之外的请求 | 通过 |

基础 HTTP 检查由脚本手动带回 Cookie。可选 `--browser` 额外用 Chromium 158.0.8127.0、Playwright 1.62.1、390×844 的全新配置运行实际页面（测试环境需能解析 playwright，且安装了受信任的 Chromium；默认 `/usr/bin/chromium`，可用 `FLOAT_TEST_CHROMIUM` 指向已安装的可执行文件）。三项通过：表单留空邀请码仍能登录合成旧账号、重启后刷新仍是同一个账号、浏览器发起登出后重载回到登录页。浏览器检查限制在回环地址和白名单请求，禁用 Service Worker。

合计 14 项；浏览器在一台 Linux x64 测试机回环运行，不等于真实 HTTPS 或 APK 验收。实际 Supabase、数据库事务、真实旧账号、HTTPS 反代、浏览器 / APK 的备份恢复、推送、Osaka ARM64 和资源开销都没有验证。先保留原站，继续在获准的隔离环境验这些项目，不切线上流量。备份与回退另见 [备份演练](./backup-rehearsal.zh-CN.md)。
