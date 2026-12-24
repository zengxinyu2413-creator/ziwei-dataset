# 4E.3 — 只读复核交接

1. 从公开数据仓 fetch origin/main，在独立 `.wt-4e3`、分支 `audit/4e3` 工作；基线 `a23b1e934812`。未修改 query-full 的代码、并发组或运行。以本提交的 Git ID 作为整合单位。
2. 仅查生产 run `51483568488` attempt 1（query-full，head `88ae5e1883616e34885d54123ae50ecea8f9ff7c`）及草稿元数据。选择已 completed/success 的 00、01、59，冻结 job ID、release ID、附件 ID/名称/状态/长度/摘要。新出现的分片不自动加入，草稿存在本身并不代表 ready。
3. 新工作流 `query-reaudit-4e3`（文件 `query-reaudit.yml`），仅负责人整合到 main 后手动派发。要在同一窗口先验 00 再小批，单次 `gh workflow run query-reaudit.yml --ref main -f mode=00-then-ready`；仅验 00 则 `mode=00`（默认）。两者择一，避免重复读取。无后台轮询、无自动重试。任一门禁或校验失败即停止后续分片，不据此判定在途产物损坏。
4. 单个公开仓标准 ubuntu-24.04 runner 顺序执行；每片重新绑定生产 job 和冻结的 draft 附件清单，只 GET 一次所需 pack、index、FE 附件正文，流式校验长度与 SHA-256；源摘要与冻结基线对齐。summary 只核元数据、不下载。复用仓库 draft-probe 的 contents:write 草稿读取配置，并非写操作；不提供 PAT 回退。鉴权仅限 API，重定向到许可 CDN 不带凭据。
5. `verify_full_shard.py` 与 `93211640f43e` 对应文件逐字节相同，运行前检查文件 SHA-256；在无 token 的子进程校验，屏蔽原始诊断。每片结束清理临时文件；不重建、不上传、不打印键或正文。只有 `VERIFIED shard=NN` 才表示该片通过 4E.3；生产 job 成功不是本次复核结论。
6. 本地仅元数据和合成测试：新增门禁测试先红后绿；`test_query_reaudit.py` 3 项、`test_full_shard.py` 9 项、`test_main_e2e.py` 8 项通过。全库 unittest discover 未全绿：既有 `test_cloud_sync.py` A3 扫描旧工作流中的 `|| true`，并在 import 时 SystemExit；未为本任务修改生产工作流。真实附件未在本地读取，未推送、未派发。
