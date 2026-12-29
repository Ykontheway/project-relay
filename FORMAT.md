# 单项目记录 v1

入口是 UTF-8 `project.json`。先读[完整示例](examples/catalog/project.json)，再按需替换材料。文件可以手审、用 Git 比较；此版不提供编辑器或身份鉴别。不同项目各自一个目录，ID 只在目录内有效。读取外部记录时可用 `--project slug` 防止串项目。

| 字段 | v1 约束 |
| --- | --- |
| format / project | 整数 1；项目标识非空。重复 JSON 键或跨类型重复 ID 均拒绝。 |
| baseline | 未知写 `null`；已知写 `{"repo":"https://github.com/owner/name","commit":"完整提交ID"}`。仅声明不等于核实。`--git-dir PATH` 在目标库检查 origin、HEAD 和洁净状态，不拉取、不切换、不改工作树。`--require-baseline` 要求真实核实；它不证明代码已经部署。 |
| evidence | 基于 Knowledge 核心的版本引用：稳定的 Relay 别名、citation/source/document/unit ID、document checksum、原文区间及引用。`path` 指向本项目目录内的规范化文本镜像，不接任意 URI。校验区间以 Unicode 字符计，左闭右开。 |
| goals / observations | 目标有负责人、结果描述、非目标和证据；观察有目标、事实描述和证据。证据是来源而非授权。 |
| decisions | 每条关联目标及证据，状态为 proposed / confirmed / superseded。生效集合只含 confirmed。非提议记录必须说明确认者、理由；已替代记录保留，唯一后继通过 replaces 指向它。替代只在同一目标内发生，链不能成环或分叉。 |
| acceptance | 稳定 ID、输入、期望、依赖的生效决策。M1 只存测试预期，状态只能是 pending；成功校验不是实现验收通过。 |

## 知识来源

知识层由 [Knowledge 核心](https://github.com/Ykontheway/knowledge) 管理。在线管理界面不参与上述链路。Relay 不建立第二套索引、不读取核心数据库内部表。`capture` 读取 `knowledge context <词> --json` 的单条 active block；把 Knowledge 字段投影为可移交引用，删除绝对路径等宿主信息，使用本地镜像核对文档版本、原文和字符范围。零条或多条时拒绝猜测。此处校验数据一致性，不能证明上游内容真实，也不会把归档时 active 误称为当前仍 active。

```sh
# 仅依赖 Python 3.11+，在仓库根目录核对已归档的公开示例
python3 -m relay validate examples/catalog/project.json --project catalog
# 有 Knowledge CLI 0.1.0 时，从四份公开材料重建证据。操作独立临时库，不接触个人知识库。
python3 -m examples.catalog.rebind
# 使用自己的材料时：把规范化原文镜像置于 ROOT 内，将下面参数替换为实际值
# knowledge context QUERY -d DATABASE --json | python3 -m relay capture --root ROOT --path sources/note.md --id S1
```

重新导入临时库时，核心可分配新的对象 ID；公开样例的离线引用是一次真实导出，不要求重新建库获得相同 ID。若生成新快照，保留其配套原文与版本，勿用新库 ID 替换历史快照。文本镜像采用 UTF-8，可含 BOM，换行规范化为 LF；若核心采用其他规范化形式，请导出相同版本的规范化全文。校验失败时退出 2，成功输出 JSON、退出 0，原记录不被修改。
