# Float Web/API：账号模式隔离打包演练

这是可在本机重建、启动和检查的 **Node 演练包**，不是上线脚本。使用原有 `scripts/local-next-server.mjs --prod`，不改产品代码、不迁移数据、不注册服务。只用合成账号；不要提供真实密钥，也不要把端口发布到外网。

### 复现

用可信、干净的 Git 检出和普通用户，在 Linux glibc 上准备 Git、tar、Node **24.24.0** 和 npm **11.21.3**。进入已提交这些工具的仓库根目录，使用空白环境启动工具（下例为 Bash）：

```bash
set -eu
repo="$PWD"
tools="$repo/tools/float-self-hosting"
work="$(mktemp -d)"
release="$work/float"
node_path="$(dirname "$(command -v node)"):/usr/local/bin:/usr/bin:/bin"
env -i PATH="$node_path" node "$tools/build.mjs" "$release"
env -i PATH="$node_path" node "$tools/test-release.mjs" "$release"
(
  cd "$release"
  env -i PATH="$node_path" node "$repo/docs/float-self-hosting/float-http-rehearsal.mjs"
)
```

首次安装需要访问 npm 官方源。已有完整、可信的目标架构 npm 缓存时，**替换**上面的构建命令为：

```bash
env -i PATH="$node_path" node "$tools/build.mjs" "$release" /absolute/path/to/npm-cache
```

缓存目录应含 `_cacache/`；缺包会失败，不回退到在线下载。可选浏览器回归：在测试机上另备 Playwright 和 Chromium，在最后的子 shell 中给 `env` 增加 `NODE_PATH=/path/to/test/node_modules FLOAT_TEST_CHROMIUM=/path/to/chromium`，并给演练脚本加 `--browser`。不要把浏览器或测试依赖装进交付目录。

### 能证明什么

- 构建只导出 HEAD 内审过的应用路径，忽略工作区未提交内容。校验 Git 输入树、锁文件摘要、npm 来源及完整性；应用输入对应补丁 [#3](https://github.com/3418943/doremy.float.phone/pull/3) 的 Next **15.5.31**。旧版本或输入变化先停下复核，不要直接改摘要跳过。安装禁用依赖脚本，再运行仓库自己的正式构建，剔除开发依赖与构建缓存。目标必须是可信私有目录下的新路径；失败不覆盖旧包。
- 构建与启动均固定 `NEXT_PUBLIC_SELF_HOSTED_MODE=false`。这里开启“自托管模式”反而会跳过账号登录。包内 `float-release.json` 留下源码版本、输入摘要、构建 ID 和架构；用于复核，不是数字签名，重复构建也不保证逐字节相同。
- `test-release.mjs` 在包外生成一次性私有 JSON 文件（0600），调用 `serve.mjs`，只监听 127.0.0.1 非特权端口。它检查 9 种无效配置均被拒绝，并在模拟后端返回 503 时验证：匿名网页和访客限制正常，登录仍失败且不发会话 Cookie。现有登录路由会把此类后端错误映射成 HTTP 400，不能把 400 一概当作输错密码。测试自行停止进程并清理夹具。
- `health.mjs PORT` 只测首页、未登录账号和受保护接口；成功仍显示 `database: not_checked`、`login: not_checked`。原有 HTTP/浏览器脚本另从包内直接启动原始入口，以内存模拟的老账号验证登录、重启保持会话和退出。两类检查不能替代真实后端验收。回环限制不是系统级出站防火墙；仅在隔离环境运行指定测试。
- 本轮实测为 Linux x64，正式构建 77 个静态页、69 条 API 路由，运行目录约 906 MiB。ARM64 glibc 在锁文件里有相应的 SWC、Sharp 等包，但**未在 ARM64 上执行**；应在同架构重建并复跑，不能复制 x64 的 `node_modules`。构建堆上限设为 6 GiB，不代表实测峰值。

### 不在本包内

真实接入须另审账号数据库、注册 RPC、Realtime、HTTPS 和 Cookie、备份恢复、推送、APK 地址、磁盘限额与回滚。第一阶段若保留既有 Supabase，注意 `/api/online/config` 会向浏览器提供项目 URL 和 anon key，不能把只在容器内部可解析的地址当成浏览器可达地址；service-role key 和 gate secret 不得注入前端或构建。视频功能还可能写入 `.watch-cache`（源码默认总额约 4 GiB），本次没有实测。切勿将演练目录当作永久数据卷。未改线上服务、域名或真实账户。
