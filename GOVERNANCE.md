# M2 项目治理领域模型

M2 先把“谁能让什么变化生效”做成可重放的本地领域模型，再进入 M3 页面。当前实现位于 `relay/governance.py`，不包含 HTTP 服务、生产身份认证、数据库或前端页面。

## 基本边界

一个 `ProjectWorkspace` 可包含多个相互隔离的项目。用户在每个项目中拥有独立成员关系和角色；`admin` 是内置管理角色，其他角色名由项目自行定义。创建项目时只要求项目 ID、名称和创建者，不强制填写目标、阶段、交付物或验收人。

项目内包含：

- 可选目标、阶段和当前阶段；
- 交付物、负责人、验收人、承诺日期和验收标准；
- 任务、负责人和依赖关系；
- 工作事实及证据引用；
- 改期等变更提议；
- 按管理点生效的锁定状态；
- 版本号、审计事件和命令幂等记录。

Knowledge 证据在这里只保存调用方提供的来源标识或固定引用，M2 不重新校验 Knowledge 文档版本；完整证据校验仍使用 M1 的 `evidence.verify_pin`。

## 权限和状态规则

| 操作 | 允许的人 | 说明 |
| --- | --- | --- |
| 项目、阶段、成员和交付物定义 | 项目管理员 | 管理员不能移除最后一个管理员。 |
| 更新工作事实、创建任务、提交复验 | 活跃成员 | 事实和任务状态不会自动变成验收结论。 |
| 交付物日期 | 管理员，或日期未锁定时由 `due_date_editor_ids` 指定的成员/负责人 | 锁定后非管理员只能提交提议。 |
| 锁定、解锁、审批提议、验收结论 | 管理员或交付物指定验收人 | 锁定的管理点要求管理员填写原因；验收人只能处理验收，不获得管理员权限。 |
| 项目目标 | 管理员 | `project:goal` 锁定后，修改必须记录原因。 |

管理点使用稳定标识：

- `project:goal`
- `deliverable:<交付物ID>:due_date`

锁定可以记录发生在哪个阶段，但切换当前阶段不会自动解锁。解锁必须由管理员显式执行；解锁不会自动批准锁定期间积压的提议。

## 并发、重复提交和审计

每个成功变更都会让项目 `version` 加一，并追加一条带操作人、时间、动作、对象、原因和前后值的事件。

- 写操作可传 `expected_version`。版本已变化时返回 `VersionConflict`，不会静默覆盖。
- 写操作可传 `command_id`。相同命令和输入重复提交时返回首次结果，不重复追加事件；同一 ID 搭配不同输入会被拒绝。
- `save(path)` 使用临时文件原子替换；`ProjectWorkspace.load(path)` 拒绝重复 JSON 键和不支持的工作区格式。

## 三列交付视图

`delivery_view(actor, project_id, deliverable_id)` 将信息分开返回：

- `commitment`：负责人、验收人、日期、标准和日期编辑策略；
- `facts`：成员补充的事实与证据；
- `management`：当前协作状态、人工验收结论、锁定状态和待处理提议。

任务完成、测试事实或提交复验都不会把交付物标记为 `accepted`。只有指定验收人或管理员调用 `record_acceptance` 后，才形成人工验收结论。

## 本地示例

```python
from relay.governance import ProjectWorkspace

ws = ProjectWorkspace()
ws.create_project('alice', 'catalog', '图书目录协作')
ws.add_member('alice', 'catalog', 'bob', ['developer'])
ws.add_member('alice', 'catalog', 'carol', ['acceptor'])

stage = ws.add_stage('alice', 'catalog', '交验期')['stage_id']
delivery = ws.add_deliverable(
    'alice', 'catalog', '多标签筛选',
    owner_id='bob', acceptor_id='carol', due_date='2027-01-10',
)['deliverable_id']

ws.lock_control_point(
    'alice', 'catalog', f'deliverable:{delivery}:due_date',
    '进入交验期，日期变更需确认', stage_id=stage,
)
ws.add_fact('bob', 'catalog', 'deliverable', delivery, '联调通过')
proposal = ws.propose_due_date(
    'bob', 'catalog', delivery, '2027-01-12', '接口依赖延期',
)['proposal_id']
ws.decide_proposal('alice', 'catalog', proposal, 'approved', '接受延期')

print(ws.delivery_view('carol', 'catalog', delivery))
```

运行 M2 测试：

```sh
python3 -m unittest tests.test_governance -v
```

## 尚未包含

M2 不实现 M3 的 Web UI、变更收件箱和 AI 影响判断，也不实现管理员可配置的推进规则引擎。M4 的事件订阅、跨工具投递和资源同步约定同样尚未实现。当前角色由调用方传入，不能视为生产级登录、组织架构同步或服务端鉴权。
