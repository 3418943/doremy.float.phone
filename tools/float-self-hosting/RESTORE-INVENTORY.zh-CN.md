# Float 迁移备份：对账门槛（本地，只读）

本工具只比较已准备好的清单，不联网，也不生成、读取或传输数据库备份；成功**不表示真数据已备份、可上线或可以删除旧库**。保持旧入口可用；未验证备份和还原前不切换。

## 三份清单

1. **独立范围**（`float-restore-scope-v1`）：在采集前固定本轮实际纳入的表与对象桶；必须包含 `table:public.app_users`、`table:public.app_sessions`、`table:public.activation_codes`。先确认主库、特调、个人云和对象桶分别迁/留/不适用；不能因为源和目标都没导出某桶，就自动把桶从范围中抹掉。例：`{"format":"float-restore-scope-v1","freeze":"fixture-run-0123","expected":["table:public.app_users","table:public.app_sessions","table:public.activation_codes","bucket:synthetic-media"]}`。
2. **源清单**（`float-restore-inventory-v1`，`side:"source"`）：获准后在同一冻结点由可信操作者从原库/已验证完整备份、对象文件独立产出。不能从恢复库倒填。必须有原账号基线，账号数为零直接不通过。
3. **还原清单**（同格式，`side:"restored"`）：从隔离实际还原结果重新计算，不能复制导出清单。两个清单顶层字段为 `format / side / freeze / entries`；每项为 `{"key":"table:public.app_users","count":1,"fingerprint":"<64位小写十六进制>"}`；桶项用 `bucket:`。同一轮三者的 `freeze` 必须相同，其他字段不参与推断。

计数之外也需比图谱和内容：表项由同一个已验证的规范化器按稳定主键顺序、相同字段和空值语义聚合，对照完整记录而非采样；桶项按对象稳定顺序，将对象键、长度和**下载字节**的 SHA-256 纳入摘要，不将 ETag 或文件数当完整性证明。两侧由同一个可信本地流程使用同一临时 HMAC 密钥得到集合的指纹（空表、空桶也计算真实指纹，不用全零占位）。不能只抄平台界面计数。若约定允许会话不迁，需在验收前单独设计受审的重登路径，不用此工具绕过既定范围。

本工具不认证来源或验证冻结真实发生，也没有提供导出器、规范化器或哈希采集器；现阶段只实测合成清单，不能假装完成生产恢复。清单和密钥都留在获准的私有位置，不上传到 GitHub、聊天或第三方服务。工具只输出匿名总项数与差异计数，不输出行、记录键、项目标识、摘要或本地路径。

```sh
python3 tools/float-self-hosting/compare_restore.py SCOPE.json SOURCE.json RESTORED.json
python3 -B -W error -m unittest discover -s tools/float-self-hosting -p test_compare_restore.py
```

退出码：0 表示给定清单对得上；1 表示覆盖、计数、指纹不符或原账号基线为空；2 表示输入无效。另需在隔离实例验真实 ACL/RLS、旧账号、激活码事务、后台工作与推送保持关闭、浏览器/APK 恢复及可以回切。新站一旦接收真实写入，必须先保留增量并对账，不直接把客户端切回去丢数据。
