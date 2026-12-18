# Float APK：旧账号和本地资料应分开验收

**不要先卸载旧包、清存储或重置账号。** 当前验证只覆盖合成资料，既没读取用户手机，也没证明正式 APK 的签名、实际站点、真实设备数据或系统下载目录可用。

## 出口：先证明文件真的存在

1. Android 壳和浏览器各自导出一份，不互相替代。全量演练选择全部模块、取消排除媒体、动态图片保留全部；若原来有内容却报 0 条或读取异常，停下核查。选择设置时，本地 ZIP 可能含云服务连接信息和其他私密配置。只由本人离线保管，不发群、不传仓库、不上传在线校验工具。
2. 区分「已生成」「系统已接手」「已落盘且可恢复」。从文件管理器找到实际 ZIP，复开并保留加密副本；同名文件要对时间、真实 ZIP 长度和本地哈希，不能拿清单里的模块大小当文件长度。用 [离线深检](../../docs/float-self-hosting/backup-rehearsal.zh-CN.md) 验证并抽查近期及较早的附件。不要仅凭通知或返回 true 签收；本候选要求 Android 10+ 的整包和分块导出写完并关闭流、且发布自己新建的条目恰好更新一行，才报告成功；失败时仅尽力删除该条目。返回成功仍不等于文件管理器已见或备份可恢复。
3. 仅在隔离的测试机或独立配置中恢复，先断开真实推送、同步和其他外发，禁止以测试名义把私密 ZIP 导到第三方站点。全部模块恢复应用干净目标；不把局部补缺视作完整迁移。导入后立即彻底退出并重新打开，核对聊天、角色、记忆、设置和媒体实际内容。检查新增、跳过、错误，不只看「导入完成」。保留旧入口与原件直至核对完成。

## 入口：能装、能登录、能找回是三回事

- [构建配置](../../android-shell/app/build.gradle) 定义 `app.floatphone.shell`、版本码 28（1.0.29），站点来自构建时 `SHELL_SITE_URL`，未配置会落到不可用的示例地址。这是源码基线，不代表已装包；[CI](../../.github/workflows/android-shell.yml) 可能使用临时调试签名，不能凭文件名判断能覆盖。对已确认来源的旧、新包在本地分别查 `apkanalyzer manifest application-id`、`apkanalyzer manifest version-code`、`apksigner verify --print-certs`。项目要求版本码升高；包名、签名不一致或旧包来源不明即停，合法换签另验。不把系统自动备份当退路。
- 先核实旧 APK 的实际入口和新站最终地址。尽量保留原 HTTPS 协议、域名及端口；同源也要验 WebView 数据和会话。换来源后，旧站跳转不能迁移浏览器存储，且 [MainActivity](../../android-shell/app/src/main/java/app/floatphone/shell/MainActivity.kt) 的原生桥校验协议、主机和规范端口，跨域可能直接转到外部浏览器。需在测试包复核实际来源、原生桥、文件保存与选择、通知落点。不要以放宽桥来源解决换域问题。
- 保持 `NEXT_PUBLIC_SELF_HOSTED_MODE=false`。用已授权的旧账号核对稳定账号 ID、免邀请码登录、重启和登出，出现首注或换成公共本地身份立即停。账号成功不证明设备资料已恢复；浏览器资料成功也不能替 WebView 签收。真实登录会更新登录记录并创建会话，不属只读核验。

## 可复跑的合成验证

Node 24.24.0、外部测试依赖 Playwright 和 Chromium。在项目根目录设置 `FLOAT_TEST_CHROMIUM` 为测试 Chromium 的绝对路径；如测试依赖另装，可用 `NODE_PATH` 指向对应依赖目录。运行 `node tools/float-self-hosting/test-device-handoff.mjs`。使用源文件中的待保存处理函数、ZIP 下载包装及下载模块，模拟状态更新、原生桥、浏览器点击和分享返回；未启动完整设置页或 Android 系统。旧包缺桥、分块失败、旧接口拒绝、分享取消、浏览器拒绝均保留待保存文件，交接成功只提醒核对。另按 [浏览器恢复演练](DEVICE-RECOVERY.zh-CN.md) 验证离线来源隔离及重启。

Android 官方资料：[覆盖安装要求](https://developer.android.com/google/play/app-updates)、[查看包标识和版本](https://developer.android.com/tools/apkanalyzer)、[核验签名](https://developer.android.com/tools/apksigner)、[自动备份限制](https://developer.android.com/identity/data/autobackup)。

### Android 8/9 同名备份离线回归

旧系统的整包和分块保存都在公共下载目录用 `CREATE_NEW` 申请新文件。同名时依次尝试如 `备份 (1).zip`，到达上限或其他写入错误会拒绝，而不是覆盖或删除旧文件。Android 10+ 的 MediaStore 路径不使用这段代码。仓库根目录运行：

```sh
out=$(mktemp -d)
javac -d "$out" android-shell/app/src/main/java/app/floatphone/shell/LegacyDownload.java tools/float-self-hosting/TestLegacyDownload.java
java -cp "$out" app.floatphone.shell.TestLegacyDownload
```

这些测试只使用一次性目录与合成字节；不代表已在手机上验证了存储权限、文件管理器、WebView、实际导出的 ZIP 或覆盖安装。

### Android 10+ 发布回执离线回归

同样用临时类目录运行：

```sh
out=$(mktemp -d)
javac -d "$out" android-shell/app/src/main/java/app/floatphone/shell/PendingDownload.java tools/float-self-hosting/TestPendingDownload.java
java -cp "$out" app.floatphone.shell.TestPendingDownload
```

测试用合成存储提供方注入打开/写入/关闭/发布异常、0 行或多行回执、清理失败，验证两种导出流程均不会把失败当成成功。行数依据 [Android ContentResolver.update](https://developer.android.com/reference/android/content/ContentResolver#update(android.net.Uri,%20android.content.ContentValues,%20java.lang.String,%20java.lang.String[]))。这不是 Android 工程编译或真实 MediaStore 验收；真机仍需验证系统下载目录、ZIP 复开和恢复。

### 壳 Activity 正常销毁时的分块清理

页面尚未 finish/abort 就关闭时，Activity 立即禁止新会话、分离仍归它所有的会话，并在后台尽力关闭流，只丢弃本次创建的 pending 行或临时下载文件。并发打开晚到的文件会被拒绝并清理。已经由 finish 取得所有权的会话按原有发布/失败规则收尾，已经完成的备份不删除。调用方仍须核对手机实际文件。这不覆盖进程被硬杀、设备断电和系统拒绝删除；不扫描或清空公共下载目录。

独立 JVM 所有权测试（不等于 Android 编译或实机）：

```sh
out=$(mktemp -d)
javac -d "$out" android-shell/app/src/main/java/app/floatphone/shell/ChunkedWrites.java tools/float-self-hosting/TestChunkedWrites.java
java -cp "$out" app.floatphone.shell.TestChunkedWrites
```
