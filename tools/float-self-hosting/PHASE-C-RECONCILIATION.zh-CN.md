# Float：阶段 C 的库表和附件对账（仅离线工具）

这是 [compare_restore.py](compare_restore.py) 的采集适配器和端到端合成测试，不是恢复器、切流器或生产批准。工具不接受数据库地址、账号、钥匙、落库或清标记指令。它不会连接数据库、修改数据库、读备份包或写对账文件。

## 安全复跑

在仓库根目录、普通 Linux 用户下，使用 [原有演练](RESTORE-MATERIALIZED.zh-CN.md) 的 PostgreSQL 17、Python 3.12 或 3.13：

```bash
env -i PATH="$(dirname "$(command -v python3)"):/usr/bin:/bin" \
  PG_BIN=/usr/lib/postgresql/17/bin \
  python3 -B -W error tools/float-self-hosting/test_phase_c.py "$PWD"
```

脚本以一次性口令在 127.0.0.1 启动临时 PostgreSQL，固定读取现有合成测试与账号 DDL，真实执行 `pg_dump`、`pg_restore`，不接现成数据库或云服务。两份数据流只在内存传递。测试覆盖 22 张合成 public 表（含 3 张账号表及留言板，其余为测试占位表，**不是生产建表清单**）、2 张 Storage 元数据表和 4 个桶；先验零文件，再验同名同大小字节变化、双方共同漏件、缺空桶、元数据变化、RLS 拦截和截断等。

## 给后续获准隔离演练的接口

1. 独立冻结 [原格式范围文件](RESTORE-INVENTORY.zh-CN.md)，包含本次**全部** public 普通表、`table:storage.buckets`、`table:storage.objects` 和每个 `bucket:桶ID`。需有三张账号表和至少一个非 `local_user` 的活动账号。不可拿账号数量代替真实旧账号登录和权限测试。仅支持普通非继承表及可直接表示的名称。新增、缺失或不支持的表不应从范围中悄悄删除。
2. 另取独立对象清单，与范围绑定同一 `freeze`。示例：`{"format":"float-storage-observation-v1","freeze":"fixture-run-0123","buckets":{"test-a":[]}}`。每个桶均须单列；每个对象为 `{"path_sha256":"…","size":2,"sha256":"…"}`，分别是**桶内原始相对路径 UTF-8 字节**的 SHA-256、实际字节数和下载内容 SHA-256（小写 64 位十六进制）。须独立核对获准项目、全部桶、分页完整性与实际对象。只有独立证实桶空才能填 `[]`；`storage.objects` 行数为零不是此证据。源与目标使用独立、不可变、私有只读根目录，每桶一子目录，空桶也要有。不可共用目录或链接，不改写对象路径；不能无损映射到目录时停止。
3. `verify_phase_c.py --sql SCOPE.json source` 和 `--sql SCOPE.json restored` 只生成 SQL。受信调用者分别在事先批准、无出站及副作用、结构已确认的冻结副本上以 `psql -X -w -qAt` 执行。每边都是单独的 [REPEATABLE READ 只读事务](https://www.postgresql.org/docs/17/transaction-iso.html)，**同名 freeze 不是同一时点的证明**，也不证明两边来源不同。新版采集 [数据库 OID](https://www.postgresql.org/docs/17/catalog-pg-database.html)、[启动时刻](https://www.postgresql.org/docs/17/functions-info.html)和已有权限可读的 [集群标识](https://www.postgresql.org/docs/17/functions-info.html#FUNCTIONS-PG-CONTROL)。两个命令虽有不同标签，但若 OID 和集群标识都相同则拒绝。任一端无权读取集群标识时，不扩权，退用 OID 和启动微秒时间；重启可漏检，巧合相同则保守拒绝。旧数据流无标记，两端都须重新采集。此检查只防误连，不证明来源、跨集群隔离或防篡改。须另有原始备份、冻结时点及覆盖范围证据。若来源不是原冻结副本，不能用后来的线上瞬时读数倒填，也不能把同一份恢复结果读两遍自证。发生读取权限不足或 [RLS 过滤错误](https://www.postgresql.org/docs/17/ddl-rowsecurity.html)要停；`row_security=off` 仅令受过滤的读取报错，不绕过 RLS，不为通过检查扩权。
4. 仅把两个进程的标准输出按源、目标顺序通过**私有内存管道**送入 `verify_phase_c.py --compare SCOPE.json OBJECTS.json SOURCE_TREE RESTORED_TREE` 的标准输入。**SQL 结果含完整敏感记录**，不得送往终端、日志、GitHub、聊天、临时明文文件或第三方；输入清单及错误日志同样保密。检查所有进程退出码，任一失败均停止，不只检查管道最后一步。使用同版本和可信类型的隔离数据库，固定代码和输入前后不变；不向不受信目标执行生成的 SQL。
5. 比较器对每行 PostgreSQL 记录文本在内存做一次性 HMAC，保留重复行，不依赖行序；同时比较列名、类型、是否可空和行数。分别实读两边的对象字节，源还须与独立清单一致。仅输出匿名状态及汇总数。退出 0 代表**给定范围匹配**，1 表示有差异，2 表示证据缺失或不支持。限制：两流合计 256 MiB、单行 16 MiB、每侧 25 万行和 4 GiB 对象、两个输入 JSON 各至多 1 MiB。结构、类型输出或平台元数据差异可能保守拒绝；先解释差异，不直接降级比对。

后续仍须独立验证：托管 Supabase 与自建目标的 schema 和版本兼容、权限/RLS、注册 RPC、角色与扩展、序列、真实旧账号、推送和回退。按 [Supabase 官方迁移说明](https://supabase.com/docs/guides/self-hosting/restore-from-platform)，数据库恢复不等于复制 Storage 文件或重新部署 Edge Functions；还须另核对自定义 auth/storage 策略和触发器、Cron、Vault。此工具不检查其余 schema，也不包含特调、个人云、手机 APK 或设备本地数据。不得凭匹配结果解除未验收标记、删除旧库或切流。
