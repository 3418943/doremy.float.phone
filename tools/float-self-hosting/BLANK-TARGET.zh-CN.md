# Phase C 补充检查：指定的空白目标，植入标记之前

适用于独立新建、尚未初始化应用的 PostgreSQL 17 裸集群。这里不读取备份、不连接数据库、不导入数据，也不执行 Network 的脚本。它是 [Network #21](https://github.com/3418943/misaki-network/pull/21)（审查基线 `ce06d727`）恢复前的可选观察点，不是 #21 准入证据，更不是生产恢复许可。

为什么要提前看？仅查用户表数量会漏掉纯视图、序列、大对象和旧角色；写过标记的目标也不是初始空白状态。已有 Supabase 模板、平台角色或扩展的目标不适用此严格档。遇到不兼容应停下重新评估，**不要清表、移除保护角色或放宽权限来过检查**。

## 离线重放

在可信、非 root 的 Linux 测试环境中使用 Python ≥3.10；`PG_BIN` 指向可信本机 PG17 二进制目录，非标准安装可指定 `PG_SHARE`。不需要外部连接、备份、服务文件或真实数据。

```sh
python3 -I -B tools/float-self-hosting/test_blank_target.py
```

测试在私有临时目录中初始化一次性数据库，仅使用 PostgreSQL [单用户模式](https://www.postgresql.org/docs/17/app-postgres.html)，不运行守护服务或创建套接字。只对这个合成库造数。它验证实际目录查询与判定器，不验证常驻实例连接、权限配置、宿主出站隔离或真实恢复。

## 观察结果的边界

- `check_blank_target.py --sql` 仅向标准输出写出固定、只读的 psql 脚本，不自动执行。真实操作需另行授权。若以后获准，由可信操作端从干净环境禁用 psql 启动文件，在唯一目标上以无表头、无格式、静默输出取得一行 JSON。SQL、连接或采集失败即停，不使用旧结果或放宽授权。
- `check_blank_target.py --check` 只从标准输入读取两行 UTF-8 JSON 对象，每行不超过 4096 字节并以 LF 结束。第一行由独立的受信创建记录提供：`version`（整数 server_version_num）、`cluster`（system_identifier 十进制字符串）、`database`（`float_rehearsal_` + 12–32 位小写字母或数字）、`oid`（整数）、`role`（初始角色）、`boot_us`（当前启动时刻）、`issued_us` 和 `expires_us`（签发及到期时刻），时间均为 UTC Unix 整数微秒。第二行才是观察值。**不能用第二行反填第一行**；测试夹具的临时锚点不用于真实流程。
- 两行同属敏感运维信息，仅在隔离环境内传递，不留在 GitHub、聊天或公共日志。判定器不签名、不认证提供者；可编辑的两行自报不能证明来源。集群启动不超过 15 分钟，参考记录有效期最多 5 分钟，观察不超过 30 秒；时钟不可信、工具异常或非零退出一律停止。
- 要求单个专用目标库及默认两个模板库，初始角色、无额外待处理事务或可见数据库会话，未开放 TCP、单个绝对路径 Unix 套接字且设置 0700，检查常见残留对象、扩展和复制配置。只检查目标库目录，不遍历模板库内容或数据目录；未覆盖所有可能的元数据、自定义文件或 OS 进程。
- 退出 0 只表示**那一刻**符合上述目录轮廓；输出始终是 `restore_authorized:false`。旧实例重启或清除对象后也可能符合轮廓，必须另有全新隔离卷、集群创建来源和持续独占证明。仅关闭 TCP 监听不等于禁止出站。还需独立证明宿主网络、推送、邮件、定时任务和扩展均已隔离。目标变化或交接间断即作废，不把观察结果串成自动恢复流水线。
- 真实私有恢复另需授权和复验。后续目标标记/逐段复查、备份与 Storage 完整性、还原后核账及回退证据均不可省略；本工具不满足其中任一项。

依据：[连接设置](https://www.postgresql.org/docs/17/runtime-config-connection.html)、[会话与服务器信息函数](https://www.postgresql.org/docs/17/functions-info.html)、[活动统计及可见性](https://www.postgresql.org/docs/17/monitoring-stats.html)。
