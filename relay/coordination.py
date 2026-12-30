"""Read models and deterministic impact explanations for project coordination.

M3 uses explicit governance state rather than an LLM to decide who acts next.
The output is deliberately explainable: every item traces to a proposal, lock,
review state, task or fact.  A later model/tool layer can replace the wording
without changing the authority rules in ProjectWorkspace.
"""
from copy import deepcopy

from .governance import ProjectWorkspace


ACTION_LABELS = {
    'fact.added': '记录了一条工作事实',
    'proposal.created': '产生了一项待确认提议',
    'proposal.approved': '提议已获批准并生效',
    'proposal.rejected': '提议已被拒绝',
    'control.locked': '管理点已锁定',
    'control.unlocked': '管理点已解除锁定',
    'deliverable.submitted_for_acceptance': '交付物已提交验收',
    'deliverable.accepted': '交付物已通过验收',
    'deliverable.changes_requested': '验收要求修改',
    'task.status_updated': '任务状态发生变化',
    'task.created': '创建了任务',
    'task.dependency_added': '更新了任务依赖',
    'member.added': '添加了项目成员',
    'member.removed': '移除了项目成员',
    'member.roles_updated': '更新了成员角色',
    'stage.created': '创建了阶段',
    'stage.changed': '切换了当前阶段',
    'deliverable.created': '创建了交付物',
    'deliverable.due_date_updated': '更新了承诺日期',
    'project.created': '创建了项目',
    'project.goal_updated': '更新了项目目标',
    'progression_rule.created': '新增了推进规则',
    'progression_rule.updated': '更新了推进规则',
}


def _admin_ids(project):
    return sorted(
        uid for uid, member in project.get('members', {}).items()
        if member.get('status') == 'active' and 'admin' in member.get('roles', [])
    )


def _member_name(project, user_id):
    return user_id or '未指定'


def _missing_submission_rules(project, deliverable_id):
    facts = [f for f in project.get('facts', [])
             if f.get('entity_type') == 'deliverable' and f.get('entity_id') == deliverable_id]
    missing = []
    for rule in project.get('progression_rules', {}).values():
        if not rule.get('enabled') or rule.get('trigger') != 'submit_for_acceptance':
            continue
        role = rule['required_role']
        satisfied = any(
            role in project.get('members', {}).get(fact.get('created_by'), {}).get('roles', [])
            and (not rule.get('require_evidence') or bool(fact.get('evidence')))
            for fact in facts
        )
        if not satisfied:
            missing.append(rule)
    return missing


def build_action_items(project):
    """Return current work items; facts alone never create an acceptance item."""
    items = []
    pid = project['id']
    admins = _admin_ids(project)

    for proposal in project.get('proposals', {}).values():
        if proposal.get('status') != 'pending':
            continue
        did = proposal.get('entity_id')
        delivery = project.get('deliverables', {}).get(did, {})
        items.append({
            'id': f'proposal:{proposal["id"]}',
            'kind': 'decision',
            'title': f'{delivery.get("title", did)} 的{proposal.get("field", "变更")}提议',
            'detail': f'{_member_name(project, proposal.get("created_by"))} 申请改为 '
                      f'{proposal.get("requested_value")}。原因：{proposal.get("reason")}',
            'project_id': pid,
            'deliverable_id': did,
            'proposal_id': proposal['id'],
            'assignee_ids': admins,
            'primary_action': 'decide_proposal',
        })

    for did, delivery in project.get('deliverables', {}).items():
        status = delivery.get('status')
        if status in {'in_progress', 'changes_requested'}:
            owner = delivery.get('owner_id')
            for rule in _missing_submission_rules(project, did):
                role_users = sorted(
                    uid for uid, member in project.get('members', {}).items()
                    if member.get('status') == 'active' and rule['required_role'] in member.get('roles', [])
                )
                assignees = sorted(set(role_users + ([owner] if owner else [])))
                items.append({
                    'id': f'rule-gap:{did}:{rule["id"]}',
                    'kind': 'rule_evidence',
                    'title': f'补齐「{delivery.get("title", did)}」的推进条件',
                    'detail': rule['description'],
                    'project_id': pid,
                    'deliverable_id': did,
                    'rule_id': rule['id'],
                    'required_role': rule['required_role'],
                    'assignee_ids': assignees,
                    'primary_action': 'add_fact',
                })
        if status == 'in_review':
            acceptor = delivery.get('acceptor_id')
            assignees = sorted(set(([acceptor] if acceptor else []) + admins))
            items.append({
                'id': f'acceptance:{did}',
                'kind': 'acceptance',
                'title': f'验收「{delivery.get("title", did)}」',
                'detail': '已有提交验收记录；需要指定验收人或管理员给出通过/退回结论。',
                'project_id': pid,
                'deliverable_id': did,
                'assignee_ids': assignees,
                'primary_action': 'record_acceptance',
            })
        elif status == 'changes_requested':
            owner = delivery.get('owner_id')
            assignees = sorted(set(([owner] if owner else []) + admins))
            acceptance = delivery.get('acceptance') or {}
            items.append({
                'id': f'revision:{did}',
                'kind': 'revision',
                'title': f'按验收意见修改「{delivery.get("title", did)}」',
                'detail': acceptance.get('reason', '验收要求修改，完成后可重新提交。'),
                'project_id': pid,
                'deliverable_id': did,
                'assignee_ids': assignees,
                'primary_action': 'submit_for_acceptance',
            })

    for task in project.get('tasks', {}).values():
        if task.get('status') == 'blocked' and task.get('assignee_id'):
            items.append({
                'id': f'task-blocked:{task["id"]}',
                'kind': 'unblock',
                'title': f'解除任务阻塞：{task.get("title", task["id"])}',
                'detail': '任务被标记为 blocked；需要负责人补充阻塞原因或更新状态。',
                'project_id': pid,
                'task_id': task['id'],
                'deliverable_id': task.get('deliverable_id'),
                'assignee_ids': [task['assignee_id']],
                'primary_action': 'update_task_status',
            })

    return items


def list_projects(workspace, actor_id):
    result = []
    for pid, raw in workspace.state.get('projects', {}).items():
        member = raw.get('members', {}).get(actor_id)
        if not member or member.get('status') != 'active':
            continue
        items = build_action_items(raw)
        mine = [item for item in items if actor_id in item['assignee_ids']]
        result.append({
            'project_id': pid,
            'name': raw.get('name'),
            'goal': raw.get('goal'),
            'version': raw.get('version'),
            'current_stage_id': raw.get('current_stage_id'),
            'roles': member.get('roles', []),
            'open_action_count': len(items),
            'my_action_count': len(mine),
        })
    return sorted(result, key=lambda x: x['project_id'])


def actor_workbench(workspace, actor_id):
    projects = list_projects(workspace, actor_id)
    needs_me = []
    for summary in projects:
        project = workspace.project_view(actor_id, summary['project_id'])
        for item in build_action_items(project):
            if actor_id in item['assignee_ids']:
                needs_me.append(item)
    return {'actor_id': actor_id, 'projects': projects, 'needs_me': needs_me}


def _fact_for_event(project, event):
    changes = event.get('changes') or {}
    fact_id = changes.get('fact_id')
    if not fact_id:
        return None
    return next((f for f in project.get('facts', []) if f['id'] == fact_id), None)


def explain_event(workspace, project_id, event_id):
    project = workspace._project(project_id)
    event = next((e for e in project.get('events', []) if e['id'] == event_id), None)
    if event is None:
        raise KeyError(event_id)

    action = event.get('action')
    entity_id = event.get('entity_id')
    headline = ACTION_LABELS.get(action, action)
    body = event.get('reason') or ''
    requires_human = False
    next_actions = []

    if action == 'fact.added':
        fact = _fact_for_event(project, event) or {}
        body = fact.get('summary') or body
        delivery = project.get('deliverables', {}).get(entity_id)
        if delivery and delivery.get('status') == 'in_review':
            next_actions.append({'kind': 'acceptance', 'deliverable_id': entity_id,
                                 'hint': '验收人可核对事实并作出验收结论。'})
        elif delivery:
            next_actions.append({'kind': 'wait_or_submit', 'deliverable_id': entity_id,
                                 'hint': '事实只更新进展；达到验收条件后由负责人显式提交验收。'})
    elif action == 'proposal.created':
        requires_human = True
        next_actions.append({'kind': 'decision', 'proposal_id': entity_id,
                             'hint': '需要管理员批准或拒绝；提议本身不改变正式承诺。'})
    elif action in {'proposal.approved', 'proposal.rejected'}:
        proposal = project.get('proposals', {}).get(entity_id, {})
        next_actions.append({'kind': 'notify_proposer', 'user_id': proposal.get('created_by'),
                             'hint': '决定已记录，相关角色视图和验收上下文引用新版本。'})
    elif action == 'control.locked':
        requires_human = True
        next_actions.append({'kind': 'route_changes_to_proposal', 'control_point': entity_id,
                             'hint': '锁定期间非管理员不能直接修改；变更应走提议和人工批准。'})
    elif action == 'control.unlocked':
        next_actions.append({'kind': 'ordinary_editing_restored', 'control_point': entity_id,
                             'hint': '普通编辑规则恢复；此前未批准的提议不会自动生效。'})
    elif action == 'deliverable.submitted_for_acceptance':
        requires_human = True
        next_actions.append({'kind': 'acceptance', 'deliverable_id': entity_id,
                             'hint': '等待指定验收人或管理员确认；提交不等于验收通过。'})
    elif action == 'deliverable.accepted':
        next_actions.append({'kind': 'notify_owner', 'deliverable_id': entity_id,
                             'hint': '验收结论已生效，可同步给发起人和下游任务。'})
    elif action == 'deliverable.changes_requested':
        requires_human = True
        next_actions.append({'kind': 'revision', 'deliverable_id': entity_id,
                             'hint': '负责人需要按验收意见修改并重新提交。'})
    elif action == 'progression_rule.created':
        requires_human = True
        next_actions.append({'kind': 'rule_published', 'rule_id': entity_id,
                             'hint': '规则已对后续提交生效；不回溯改变已经形成的验收结论。'})
    elif action == 'progression_rule.updated':
        next_actions.append({'kind': 'rule_rechecked', 'rule_id': entity_id,
                             'hint': '规则版本已更新；后续推进按当前启用版本校验。'})

    return {
        'event_id': event_id,
        'version': event.get('version'),
        'headline': headline,
        'body': body,
        'actor_id': event.get('actor_id'),
        'at': event.get('at'),
        'requires_human': requires_human,
        'next_actions': next_actions,
    }


def project_dashboard(workspace, actor_id, project_id, *, timeline_limit=50):
    project = workspace.project_view(actor_id, project_id)
    stages = list(project.get('stages', {}).values())
    deliverables = []
    for did in project.get('deliverables', {}):
        view = workspace.delivery_view(actor_id, project_id, did)
        tasks = [
            deepcopy(task) for task in project.get('tasks', {}).values()
            if task.get('deliverable_id') == did
        ]
        view['tasks'] = tasks
        deliverables.append(view)

    events = list(reversed(project.get('events', [])))[-timeline_limit:]
    timeline = []
    for event in reversed(events):
        item = deepcopy(event)
        item['label'] = ACTION_LABELS.get(event.get('action'), event.get('action'))
        fact = _fact_for_event(project, event)
        if fact:
            item['fact'] = fact
        timeline.append(item)

    return {
        'project': project,
        'stages': stages,
        'current_stage_id': project.get('current_stage_id'),
        'deliverables': deliverables,
        'unlinked_tasks': [
            deepcopy(task) for task in project.get('tasks', {}).values()
            if not task.get('deliverable_id')
        ],
        'action_items': build_action_items(project),
        'timeline': timeline,
        'coordination_note': '影响清单由 M3 显式规则生成；事实、提议、锁定和验收结论不会互相替代。',
    }
