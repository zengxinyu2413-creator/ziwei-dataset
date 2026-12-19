# ziwei-dataset

紫微斗数研究工具的版本化数据资源、查询索引、完整性验证及可复现研究程序。

## 重要声明 / Important notices

- 本仓库为**独立维护的紫微斗数研究项目数据资源**，**并非原作者官方项目**。
- 原始解读数据的**原作者为 Renhuai123 及 Ouranic**，原项目地址：
  <https://github.com/Renhuai123/ziwei-doushu>
- 本仓库**不将第三方数据声明为本人独占版权**。原始版本、原始许可证、数据生成引擎版本、
  原始发布说明均在对应 Release 中完整保留。
- 压缩文件保持**原始字节内容**（未修改、未解压、未重新生成），以官方 SHA256 摘要校验。

## 上游许可 / Upstream licenses

| 资产 | 许可 |
|---|---|
| 代码 (Renhuai123/ziwei-doushu) | MIT |
| 解读数据集 | CC BY 4.0 |
| 课堂笔记 / 部分资料 | CC BY-NC-SA 4.0（按上游声明） |

署名与许可信息逐项保留在上游 README / DATASET-LICENSE 及本仓库 Release 说明中。

## Release 命名

| 本仓库 tag | 上游 tag | 说明 |
|---|---|---|
| `final-edition-original` | `final-edition` | 66 个附件：60 个甲子分片 + 配套文件 |
| （后续）`v6.0-all-humanity-original` | `v6.0-all-humanity` | |
| （后续）`v5.0-1950-2050-original` | `v5.0-1950-2050` | |
| （后续）`v4.0-13d-original` | `v4.0-13d` | |
| （后续）`v3.0-samples-original` | `v3.0-samples` | |

## 状态清单

`sync/state/*.json` 记录每个附件的迁移与校验状态：
`PENDING / TRANSFERRING / TRANSFERRED / HASH_VERIFIED / RESTORE_VERIFIED / BLOCKED`

## 迁移方式

由 GitHub Actions（免费标准 `ubuntu-latest`）在云端临时目录逐片处理：
下载 → 校验字节数 → 校验 SHA256 → 上传 → 复核目标摘要 → 写检查点 → 释放临时文件。
**原始数据不下载到任何个人电脑。** 不使用 Actions Artifacts 长期保存原始数据。
