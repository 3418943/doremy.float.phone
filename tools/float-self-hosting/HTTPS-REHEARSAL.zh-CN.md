# Float：本机 HTTPS 登录与主机隔离演练

这个脚本验证 **已打包的 Float 安装目录**通过一个临时 TLS 反代后还能按账号模式登录。它不会连接任何现网站点、服务、域名或真实账号，也不会改系统证书。脚本里的 Node 代理只用来演练，不是生产反代配置。

## 复现

普通用户在 Linux 上使用与构建包相同的 Node 24.24.0，并安装 OpenSSL、certutil（Debian 系发行版对应 `libnss3-tools`）、Chromium/Playwright。浏览器必须是能独立启动的真实 Chromium 可执行文件。先按同目录 [自托管演练说明](README.zh-CN.md) 构建，再在仓库根目录运行：

```bash
node_path="$(dirname "$(command -v node)"):/usr/local/bin:/usr/bin:/bin"
env -i PATH="$node_path" \
  FLOAT_TEST_CHROMIUM=/absolute/path/to/chromium \
  NODE_PATH=/absolute/path/to/playwright-node_modules \
  node tools/float-self-hosting/test-https-proxy.mjs /absolute/path/to/float-release
```

脚本固定正式包的应用输入摘要与合成启动器，拒绝其他产品或生产入口。三个监听端均使用 127.0.0.1 的动态端口。它生成同一个临时 CA 和一张含两个不同主机名的站点证书，在全新的独立 Chromium HOME/NSS 数据库中导入该 CA。主机名只由测试浏览器本地映射，不改系统 DNS、hosts 或信任库；没有忽略证书错误。Node 客户端只在本次请求显式信任测试 CA。关闭浏览器和服务后删除私有夹具。

## 实测

Linux x64、Node 24.24.0、Chromium 158.0.8127.0 实际通过 7 组：

1. 临时 CA 签出包含两个测试主机名的证书；两端受信校验成功。Node 默认信任和新建空信任 Chromium 均拒绝该临时链。
2. 原有 Next 正式入口由包内合成启动器启动，应用服务器、HTTPS 代理和假后端均只走回环。普通请求的 Host、转发协议、端口及客户端地址由反代重建。
3. 指纹静态 JS 的 `immutable` 缓存仍有效；代理对动态与带 Cookie 的响应强制 `private, no-store`，不让旧的条件请求替代匿名或登录响应。
4. Chromium 在主机 A 显示正式首页，用合成旧账号登录，不用再次填邀请码。两枚会话 Cookie 均为 host-only、Secure、HttpOnly、SameSite=Lax。
5. 同一浏览器切到**不同主机名** B，未携带 A 的 Cookie，仍是匿名，受保护 API 返回 401。单纯换端口不是 Cookie 隔离。
6. 受保护的联机配置仅在登录后读到预设的合成后端地址及合成 anon key；转发不替换项目 URL，响应中没有登录密码、服务角色密钥或签名密钥。没有建立 Realtime 连接。
7. 不重启代理和合成后端，重启 Float 后原会话仍可用；登出后服务端会话和浏览器 Cookie 都移除，下次检查经过代理并返回匿名态。

## 上线前仍须核对

将实际反代按同样原则单独验收：固定且允许的主机、从可信连接重建转发头、不缓存个人数据、用正式 TLS 链验旧账号。这里没有安装 Nginx/Caddy、测试 CDN 缓存或同域的旧版本兼容，也没触碰真实 Supabase、浏览器 Realtime、APK/WebView、ARM64 或生产证书。换主机名后旧 Cookie 不自动迁移；本演练只证明**重新登录**后能用合成的旧账号，不证明真实账号恢复完毕。

参考：[Chromium Linux 私有证书库](https://chromium.googlesource.com/chromium/src.git/+/master/docs/linux/cert_management.md)、[Next.js 反代与缓存](https://nextjs.org/docs/pages/guides/self-hosting)。
