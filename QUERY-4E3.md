# 4E.3 只读复核交接

既有 run 51502114714（attempt 1，33484d90257a）成功；verify job 159162967780 的逐片 VERIFIED 回执为 00、01、59。不要重跑旧模式。

生产 run 51483568488（attempt 1，88ae5e188361）本次快照为 in_progress：31 片 completed/success，30、31 尚在途。已真实复核 3/60（ready 中 3/31）；仅冻结 02–29 共 28 片，新增批次尚未执行。生产成功和元数据匹配都不是内容复核通过。

整合到 main 后，仅由负责人确认本批未曾派发，再单次执行 `gh workflow run query-reaudit.yml -R zengxinyu2413-creator/ziwei-dataset --ref main`。不要重复启动整个矩阵。若部分失败，下批基于新的逐片回执扣除成功集合、单独冻结。工作流不扫描新增分片，不重建或更新 Release。

每片复核前重新绑定生产 job、源及派生草稿资产 ID、长度和 SHA-256。公开仓标准 ubuntu-24.04，每 job 一片、最多并行两片，仅在 runner 临时目录读取源、pack、index；summary 仅核元数据。真实验证器与 93211640f43e 的 sync/verify_full_shard.py 字节相同，启动前校验 SHA-256。不上传 Artifact，不使用 LFS，仅输出脱敏回执。
