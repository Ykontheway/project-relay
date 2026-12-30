"""Explicit command boundary used by the M3 HTTP demo and tests."""
from .coordination import actor_workbench, explain_event, project_dashboard
from .governance import GovernanceError, ProjectWorkspace


MUTATION_COMMANDS = {
    'create_project',
    'add_fact',
    'propose_due_date',
    'decide_proposal',
    'lock_due_date',
    'unlock_due_date',
    'submit_for_acceptance',
    'record_acceptance',
    'update_task_status',
    'add_progression_rule',
    'update_progression_rule',
}


def _common(payload):
    return {
        'expected_version': payload.get('expected_version'),
        'command_id': payload.get('command_id'),
    }


def dispatch(workspace: ProjectWorkspace, actor_id: str, command: str, payload: dict):
    if not isinstance(payload, dict):
        raise GovernanceError('command payload must be an object')
    if command not in MUTATION_COMMANDS:
        raise GovernanceError(f'unsupported command: {command}')

    project_id = payload.get('project_id')

    if command == 'create_project':
        return workspace.create_project(
            actor_id, payload['project_id'], payload['name'], payload.get('goal'),
        )

    if command == 'add_fact':
        return workspace.add_fact(
            actor_id, project_id, payload.get('entity_type', 'deliverable'),
            payload['entity_id'], payload['summary'],
            evidence=payload.get('evidence') or [], **_common(payload),
        )

    if command == 'propose_due_date':
        return workspace.propose_due_date(
            actor_id, project_id, payload['deliverable_id'],
            payload['due_date'], payload['reason'], **_common(payload),
        )

    if command == 'decide_proposal':
        return workspace.decide_proposal(
            actor_id, project_id, payload['proposal_id'],
            payload['decision'], payload['reason'], **_common(payload),
        )

    if command in {'lock_due_date', 'unlock_due_date'}:
        point = f'deliverable:{payload["deliverable_id"]}:due_date'
        method = workspace.lock_control_point if command == 'lock_due_date' else workspace.unlock_control_point
        kwargs = _common(payload)
        if command == 'lock_due_date':
            kwargs['stage_id'] = payload.get('stage_id')
        return method(actor_id, project_id, point, payload['reason'], **kwargs)

    if command == 'submit_for_acceptance':
        return workspace.submit_for_acceptance(
            actor_id, project_id, payload['deliverable_id'],
            summary=payload.get('summary'), evidence=payload.get('evidence'), **_common(payload),
        )

    if command == 'record_acceptance':
        return workspace.record_acceptance(
            actor_id, project_id, payload['deliverable_id'],
            payload['decision'], payload['reason'], **_common(payload),
        )

    if command == 'update_task_status':
        return workspace.update_task_status(
            actor_id, project_id, payload['task_id'], payload['status'], **_common(payload),
        )

    if command == 'add_progression_rule':
        return workspace.add_progression_rule(
            actor_id, project_id, payload.get('trigger', 'submit_for_acceptance'),
            payload['required_role'], payload['description'],
            require_evidence=payload.get('require_evidence', False), **_common(payload),
        )

    if command == 'update_progression_rule':
        return workspace.update_progression_rule(
            actor_id, project_id, payload['rule_id'],
            required_role=payload.get('required_role'), description=payload.get('description'),
            enabled=payload.get('enabled'), **_common(payload),
        )

    raise GovernanceError(f'command not wired: {command}')  # pragma: no cover


def command_response(workspace, actor_id, result):
    project_id = result.get('project_id')
    response = {
        'ok': True,
        'result': result,
        'workbench': actor_workbench(workspace, actor_id),
    }
    if project_id:
        response['dashboard'] = project_dashboard(workspace, actor_id, project_id)
    if result.get('event_id') and project_id:
        response['impact'] = explain_event(workspace, project_id, result['event_id'])
    return response
