"""M2 project governance: optional project shape, explicit authority and audit.

This module is intentionally a local domain model, not an authentication system.
Callers must resolve the acting user and enforce workspace/API permissions before
mutating state.  Every successful mutation records the resulting project version.
"""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from uuid import uuid4

from .records import read_json

ID_PATTERN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]*$')
TASK_STATUSES = {'todo', 'in_progress', 'blocked', 'in_review', 'done'}
ACCEPTANCE_DECISIONS = {'accepted', 'changes_requested'}


class GovernanceError(ValueError):
    """Base class for predictable governance failures."""


class NotFound(GovernanceError):
    pass


class PermissionDenied(GovernanceError):
    pass


class VersionConflict(GovernanceError):
    pass


class ValidationError(GovernanceError):
    pass


def _text(value, field, *, required=True):
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f'{field} must be a non-empty string')
    return value.strip()


def _ident(value, field):
    value = _text(value, field)
    if not ID_PATTERN.fullmatch(value):
        raise ValidationError(f'{field} contains unsupported characters')
    return value


def _now():
    return datetime.now(timezone.utc).isoformat()


class ProjectWorkspace:
    """Owns multiple isolated projects and their append-only governance events."""

    def __init__(self, state=None, *, clock=None):
        if state is None:
            state = {'format': 1, 'projects': {}}
        if not isinstance(state, dict) or state.get('format') != 1 or not isinstance(state.get('projects'), dict):
            raise ValidationError('unsupported workspace format')
        for project in state['projects'].values():
            project.setdefault('progression_rules', {})
        self.state = state
        self._clock = clock or _now

    @classmethod
    def load(cls, path, *, clock=None):
        path = Path(path)
        with path.open(encoding='utf-8') as stream:
            return cls(read_json(stream), clock=clock)

    def save(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f'.{path.name}.{uuid4().hex}.tmp')
        try:
            temporary.write_text(json.dumps(self.state, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            temporary.replace(path)
        finally:
            if temporary.exists():
                temporary.unlink()

    def _project(self, project_id):
        project_id = _ident(project_id, 'project_id')
        project = self.state['projects'].get(project_id)
        if project is None:
            raise NotFound(f'unknown project: {project_id}')
        project.setdefault('progression_rules', {})
        return project

    def _member(self, project, actor_id, *, admin=False):
        actor_id = _ident(actor_id, 'actor_id')
        member = project.get('members', {}).get(actor_id)
        if not member or member.get('status') != 'active':
            raise PermissionDenied('actor is not an active project member')
        roles = member.get('roles', [])
        if not isinstance(roles, list):
            raise ValidationError('invalid member roles')
        if admin and 'admin' not in roles:
            raise PermissionDenied('project administrator permission required')
        return member

    def _next_id(self, project, prefix):
        project['seq'] = int(project.get('seq', 0)) + 1
        return f'{prefix}{project["seq"]}'

    def _begin(self, project, expected_version, command_id, fingerprint):
        if command_id is not None:
            command_id = _ident(command_id, 'command_id')
            previous = project.get('command_results', {}).get(command_id)
            if previous is not None:
                if previous.get('fingerprint') != fingerprint:
                    raise VersionConflict(f'command_id {command_id} was used with different input')
                return deepcopy(previous['result']), True
        if expected_version is not None:
            if type(expected_version) is not int or expected_version < 0:
                raise ValidationError('expected_version must be a non-negative integer')
            if project['version'] != expected_version:
                raise VersionConflict(
                    f'project version changed: expected {expected_version}, actual {project["version"]}'
                )
        return None, False

    def _finish(self, project, *, actor, action, entity_type, entity_id, changes=None,
                reason=None, command_id=None, fingerprint=None, extra=None):
        project['version'] += 1
        event_id = self._next_id(project, 'E')
        event = {
            'id': event_id,
            'version': project['version'],
            'at': self._clock(),
            'actor_id': actor,
            'action': action,
            'entity_type': entity_type,
            'entity_id': entity_id,
            'reason': reason,
            'changes': changes or {},
        }
        project.setdefault('events', []).append(event)
        result = {
            'project_id': project['id'],
            'version': project['version'],
            'event_id': event_id,
            'action': action,
            'entity_type': entity_type,
            'entity_id': entity_id,
        }
        if extra:
            result.update(extra)
        if command_id is not None:
            project.setdefault('command_results', {})[command_id] = {
                'fingerprint': fingerprint,
                'result': deepcopy(result),
            }
        return deepcopy(result)

    @staticmethod
    def _fingerprint(payload):
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)

    def create_project(self, actor_id, project_id, name, goal=None):
        actor_id = _ident(actor_id, 'actor_id')
        project_id = _ident(project_id, 'project_id')
        name = _text(name, 'name')
        goal = _text(goal, 'goal', required=False)
        if project_id in self.state['projects']:
            raise VersionConflict(f'project already exists: {project_id}')
        now = self._clock()
        project = {
            'id': project_id,
            'name': name,
            'goal': goal,
            'current_stage_id': None,
            'members': {
                actor_id: {
                    'roles': ['admin'],
                    'status': 'active',
                    'joined_at': now,
                }
            },
            'stages': {},
            'deliverables': {},
            'tasks': {},
            'facts': [],
            'proposals': {},
            'progression_rules': {},
            'control_points': {},
            'seq': 0,
            'version': 0,
            'events': [],
            'command_results': {},
        }
        self.state['projects'][project_id] = project
        return self._finish(
            project, actor=actor_id, action='project.created', entity_type='project',
            entity_id=project_id, changes={'name': name, 'goal': goal},
        )

    def update_project_goal(self, actor_id, project_id, goal, *, reason=None,
                            expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id, admin=True)
        goal = _text(goal, 'goal')
        point = 'project:goal'
        if self._locked(project, point) and not (isinstance(reason, str) and reason.strip()):
            raise ValidationError('changing a locked control point requires a reason')
        if self._locked(project, point):
            reason = reason.strip()
        if project.get('goal') == goal:
            raise ValidationError('project goal is unchanged')
        fingerprint = self._fingerprint(('goal', goal, reason, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        before = project.get('goal')
        project['goal'] = goal
        return self._finish(
            project, actor=actor_id, action='project.goal_updated', entity_type='project',
            entity_id=project['id'], reason=reason,
            changes={'before': before, 'after': goal, 'locked': self._locked(project, point)},
            command_id=command_id, fingerprint=fingerprint,
        )

    def add_member(self, actor_id, project_id, user_id, roles, *,
                   expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id, admin=True)
        user_id = _ident(user_id, 'user_id')
        if not isinstance(roles, list) or not roles or not all(isinstance(r, str) and r.strip() for r in roles):
            raise ValidationError('roles must be a non-empty list of role names')
        roles = sorted({r.strip() for r in roles})
        existing = project['members'].get(user_id)
        if existing and existing.get('status') == 'active':
            raise VersionConflict(f'active member already exists: {user_id}')
        fingerprint = self._fingerprint(('add_member', user_id, roles, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        now = self._clock()
        if existing:
            before = {'status': existing.get('status'), 'roles': existing.get('roles', [])}
            existing.update({'status': 'active', 'roles': roles, 'joined_at': now, 'removed_at': None})
        else:
            before = None
            project['members'][user_id] = {'roles': roles, 'status': 'active', 'joined_at': now}
        return self._finish(
            project, actor=actor_id, action='member.added', entity_type='member',
            entity_id=user_id, changes={'before': before, 'after': {'status': 'active', 'roles': roles}},
            command_id=command_id, fingerprint=fingerprint,
        )

    def set_member_roles(self, actor_id, project_id, user_id, roles, *,
                        expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id, admin=True)
        user_id = _ident(user_id, 'user_id')
        if not isinstance(roles, list) or not roles or not all(isinstance(r, str) and r.strip() for r in roles):
            raise ValidationError('roles must be a non-empty list of role names')
        roles = sorted({r.strip() for r in roles})
        member = project['members'].get(user_id)
        if not member or member.get('status') != 'active':
            raise NotFound(f'active member not found: {user_id}')
        if 'admin' not in roles and self._active_admin_count(project, excluding=user_id) == 0:
            raise ValidationError('project must retain at least one active administrator')
        fingerprint = self._fingerprint(('set_member_roles', user_id, roles, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        old_roles = member.get('roles', [])
        member['roles'] = roles
        return self._finish(
            project, actor=actor_id, action='member.roles_updated', entity_type='member',
            entity_id=user_id, changes={'before': old_roles, 'after': roles},
            command_id=command_id, fingerprint=fingerprint,
        )

    def remove_member(self, actor_id, project_id, user_id, *,
                      expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id, admin=True)
        user_id = _ident(user_id, 'user_id')
        member = project['members'].get(user_id)
        if not member or member.get('status') != 'active':
            raise NotFound(f'active member not found: {user_id}')
        if 'admin' in member.get('roles', []) and self._active_admin_count(project, excluding=user_id) == 0:
            raise ValidationError('project must retain at least one active administrator')
        fingerprint = self._fingerprint(('remove_member', user_id, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        member['status'] = 'removed'
        member['roles'] = []
        member['removed_at'] = self._clock()
        return self._finish(
            project, actor=actor_id, action='member.removed', entity_type='member',
            entity_id=user_id, command_id=command_id, fingerprint=fingerprint,
        )

    @staticmethod
    def _active_admin_count(project, excluding=None):
        return sum(
            1 for uid, member in project.get('members', {}).items()
            if uid != excluding and member.get('status') == 'active' and 'admin' in member.get('roles', [])
        )

    def add_stage(self, actor_id, project_id, name, *, stage_id=None,
                  expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id, admin=True)
        name = _text(name, 'name')
        if stage_id is not None:
            stage_id = _ident(stage_id, 'stage_id')
            if stage_id in project['stages']:
                raise VersionConflict(f'stage already exists: {stage_id}')
        fingerprint = self._fingerprint(('add_stage', name, stage_id, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        stage_id = stage_id or self._next_id(project, 'S')
        project['stages'][stage_id] = {
            'id': stage_id, 'name': name, 'created_by': actor_id, 'created_at': self._clock(),
        }
        if project['current_stage_id'] is None:
            project['current_stage_id'] = stage_id
        return self._finish(
            project, actor=actor_id, action='stage.created', entity_type='stage',
            entity_id=stage_id, changes={'name': name}, command_id=command_id,
            fingerprint=fingerprint, extra={'stage_id': stage_id},
        )

    def set_current_stage(self, actor_id, project_id, stage_id, *,
                         expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id, admin=True)
        stage_id = _ident(stage_id, 'stage_id')
        if stage_id not in project['stages']:
            raise NotFound(f'unknown stage: {stage_id}')
        fingerprint = self._fingerprint(('set_current_stage', stage_id, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        old = project['current_stage_id']
        project['current_stage_id'] = stage_id
        # Stage transition deliberately does not unlock any control point.
        return self._finish(
            project, actor=actor_id, action='stage.changed', entity_type='stage',
            entity_id=stage_id, changes={'before': old, 'after': stage_id},
            command_id=command_id, fingerprint=fingerprint,
        )

    def lock_control_point(self, actor_id, project_id, point, reason, *,
                           stage_id=None, expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id, admin=True)
        point = self._valid_point(project, point)
        reason = _text(reason, 'reason')
        if stage_id is not None and stage_id not in project['stages']:
            raise NotFound(f'unknown stage: {stage_id}')
        fingerprint = self._fingerprint(('lock', point, reason, stage_id, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        previous = project['control_points'].get(point, {})
        lock = {
            'point': point,
            'locked': True,
            'reason': reason,
            'stage_id': stage_id or project['current_stage_id'],
            'locked_by': actor_id,
            'locked_at': self._clock(),
            'unlocked_by': None,
            'unlocked_at': None,
            'unlock_reason': None,
            'lock_count': int(previous.get('lock_count', 0)) + 1,
        }
        project['control_points'][point] = lock
        return self._finish(
            project, actor=actor_id, action='control.locked', entity_type='control_point',
            entity_id=point, reason=reason, changes={'stage_id': lock['stage_id']},
            command_id=command_id, fingerprint=fingerprint,
        )

    def unlock_control_point(self, actor_id, project_id, point, reason, *,
                            expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id, admin=True)
        point = self._valid_point(project, point)
        reason = _text(reason, 'reason')
        control = project['control_points'].get(point)
        if not control or not control.get('locked'):
            raise VersionConflict(f'control point is not locked: {point}')
        fingerprint = self._fingerprint(('unlock', point, reason, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        control.update({
            'locked': False,
            'unlocked_by': actor_id,
            'unlocked_at': self._clock(),
            'unlock_reason': reason,
        })
        return self._finish(
            project, actor=actor_id, action='control.unlocked', entity_type='control_point',
            entity_id=point, reason=reason, command_id=command_id, fingerprint=fingerprint,
        )

    def _valid_point(self, project, point):
        point = _text(point, 'control_point')
        if point == 'project:goal':
            return point
        match = re.fullmatch(r'deliverable:([A-Za-z0-9_.-]+):due_date', point)
        if match and match.group(1) in project['deliverables']:
            return point
        raise ValidationError(f'unsupported or unknown control point: {point}')

    def _locked(self, project, point):
        control = project['control_points'].get(point)
        return bool(control and control.get('locked'))

    def add_deliverable(self, actor_id, project_id, title, *, stage_id=None,
                       owner_id=None, acceptor_id=None, due_date=None, criteria=None,
                       due_date_editor_ids=None, expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id, admin=True)
        title = _text(title, 'title')
        if stage_id is not None and stage_id not in project['stages']:
            raise NotFound(f'unknown stage: {stage_id}')
        for user_id in (owner_id, acceptor_id):
            if user_id is not None:
                self._member(project, user_id)
        due_date = _text(due_date, 'due_date', required=False)
        criteria = _text(criteria, 'criteria', required=False)
        if due_date_editor_ids is None:
            due_date_editor_ids = [owner_id] if owner_id else []
        if not isinstance(due_date_editor_ids, list) or not all(isinstance(x, str) for x in due_date_editor_ids):
            raise ValidationError('due_date_editor_ids must be a list of user ids')
        for user_id in due_date_editor_ids:
            self._member(project, user_id)
        fingerprint = self._fingerprint((
            'add_deliverable', title, stage_id, owner_id, acceptor_id, due_date,
            criteria, due_date_editor_ids, expected_version,
        ))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        deliverable_id = self._next_id(project, 'D')
        project['deliverables'][deliverable_id] = {
            'id': deliverable_id,
            'stage_id': stage_id or project['current_stage_id'],
            'title': title,
            'owner_id': owner_id,
            'acceptor_id': acceptor_id,
            'due_date': due_date,
            'criteria': criteria,
            'due_date_editor_ids': sorted(set(due_date_editor_ids)),
            'status': 'in_progress',
            'acceptance': None,
            'submitted_by': None,
            'submitted_at': None,
            'created_by': actor_id,
            'created_at': self._clock(),
        }
        return self._finish(
            project, actor=actor_id, action='deliverable.created', entity_type='deliverable',
            entity_id=deliverable_id, changes={'title': title, 'due_date': due_date},
            command_id=command_id, fingerprint=fingerprint, extra={'deliverable_id': deliverable_id},
        )

    def update_due_date(self, actor_id, project_id, deliverable_id, due_date, *,
                        reason=None, expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id)
        deliverable_id = _ident(deliverable_id, 'deliverable_id')
        deliverable = project['deliverables'].get(deliverable_id)
        if deliverable is None:
            raise NotFound(f'unknown deliverable: {deliverable_id}')
        due_date = _text(due_date, 'due_date')
        point = f'deliverable:{deliverable_id}:due_date'
        is_admin = 'admin' in project['members'][actor_id].get('roles', [])
        locked = self._locked(project, point)
        if locked and not is_admin:
            raise PermissionDenied('due date is locked by a project administrator; submit a proposal instead')
        if not locked and not is_admin and actor_id not in deliverable.get('due_date_editor_ids', []):
            raise PermissionDenied('actor cannot edit this deliverable due date')
        if locked and is_admin and not _text(reason, 'reason', required=False):
            raise ValidationError('changing a locked control point requires a reason')
        if deliverable.get('due_date') == due_date:
            raise ValidationError('due date is unchanged')
        fingerprint = self._fingerprint(('due_date', deliverable_id, due_date, reason, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        before = deliverable.get('due_date')
        deliverable['due_date'] = due_date
        return self._finish(
            project, actor=actor_id, action='deliverable.due_date_updated',
            entity_type='deliverable', entity_id=deliverable_id, reason=reason,
            changes={'field': 'due_date', 'before': before, 'after': due_date, 'locked': locked},
            command_id=command_id, fingerprint=fingerprint,
        )

    def add_fact(self, actor_id, project_id, entity_type, entity_id, summary, *,
                 evidence=None, expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id)
        summary = _text(summary, 'summary')
        if evidence is not None and (
            not isinstance(evidence, list) or not all(isinstance(x, (str, dict)) for x in evidence)
        ):
            raise ValidationError('evidence must be a list of source ids or pinned references')
        self._require_entity(project, entity_type, entity_id)
        fingerprint = self._fingerprint(('fact', entity_type, entity_id, summary, evidence, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        fact = {
            'id': self._next_id(project, 'F'),
            'entity_type': entity_type,
            'entity_id': entity_id,
            'summary': summary,
            'evidence': evidence or [],
            'created_by': actor_id,
            'created_at': self._clock(),
        }
        project['facts'].append(fact)
        return self._finish(
            project, actor=actor_id, action='fact.added', entity_type=entity_type,
            entity_id=entity_id, changes={'fact_id': fact['id'], 'summary': summary},
            command_id=command_id, fingerprint=fingerprint, extra={'fact_id': fact['id']},
        )

    def _require_entity(self, project, entity_type, entity_id):
        entity_id = _ident(entity_id, 'entity_id')
        if entity_type == 'project':
            if entity_id != project['id']:
                raise NotFound('fact belongs to another project')
        elif entity_type == 'deliverable':
            if entity_id not in project['deliverables']:
                raise NotFound(f'unknown deliverable: {entity_id}')
        elif entity_type == 'task':
            if entity_id not in project['tasks']:
                raise NotFound(f'unknown task: {entity_id}')
        else:
            raise ValidationError('unsupported fact entity type')

    def propose_due_date(self, actor_id, project_id, deliverable_id, due_date, reason, *,
                        expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id)
        deliverable_id = _ident(deliverable_id, 'deliverable_id')
        if deliverable_id not in project['deliverables']:
            raise NotFound(f'unknown deliverable: {deliverable_id}')
        due_date = _text(due_date, 'due_date')
        reason = _text(reason, 'reason')
        if project['deliverables'][deliverable_id].get('due_date') == due_date:
            raise ValidationError('requested due date equals the current value')
        fingerprint = self._fingerprint(('propose', deliverable_id, due_date, reason, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        proposal_id = self._next_id(project, 'P')
        proposal = {
            'id': proposal_id,
            'entity_type': 'deliverable',
            'entity_id': deliverable_id,
            'field': 'due_date',
            'requested_value': due_date,
            'reason': reason,
            'status': 'pending',
            'created_by': actor_id,
            'created_at': self._clock(),
            'decided_by': None,
            'decided_at': None,
            'decision_reason': None,
        }
        project['proposals'][proposal_id] = proposal
        return self._finish(
            project, actor=actor_id, action='proposal.created', entity_type='proposal',
            entity_id=proposal_id, changes={'requested_value': due_date}, reason=reason,
            command_id=command_id, fingerprint=fingerprint, extra={'proposal_id': proposal_id},
        )

    def decide_proposal(self, actor_id, project_id, proposal_id, decision, reason, *,
                        expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id, admin=True)
        proposal_id = _ident(proposal_id, 'proposal_id')
        proposal = project['proposals'].get(proposal_id)
        if proposal is None:
            raise NotFound(f'unknown proposal: {proposal_id}')
        if proposal['status'] != 'pending':
            raise VersionConflict(f'proposal already {proposal["status"]}')
        if decision not in {'approved', 'rejected'}:
            raise ValidationError('decision must be approved or rejected')
        reason = _text(reason, 'reason')
        fingerprint = self._fingerprint(('decide', proposal_id, decision, reason, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        changes = {'decision': decision, 'field': proposal['field']}
        if decision == 'approved':
            if proposal['entity_type'] != 'deliverable' or proposal['field'] != 'due_date':
                raise ValidationError('unsupported proposal target')
            deliverable = project['deliverables'][proposal['entity_id']]
            changes['before'] = deliverable.get('due_date')
            changes['after'] = proposal['requested_value']
            deliverable['due_date'] = proposal['requested_value']
        proposal.update({
            'status': decision,
            'decided_by': actor_id,
            'decided_at': self._clock(),
            'decision_reason': reason,
        })
        return self._finish(
            project, actor=actor_id, action=f'proposal.{decision}', entity_type='proposal',
            entity_id=proposal_id, reason=reason, changes=changes,
            command_id=command_id, fingerprint=fingerprint,
        )

    def add_progression_rule(self, actor_id, project_id, trigger, required_role, description, *,
                             require_evidence=False, expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id, admin=True)
        if trigger != 'submit_for_acceptance':
            raise ValidationError('only submit_for_acceptance rules are supported in M3')
        required_role = _text(required_role, 'required_role')
        description = _text(description, 'description')
        if not isinstance(require_evidence, bool):
            raise ValidationError('require_evidence must be boolean')
        fingerprint = self._fingerprint(
            ('rule.create', trigger, required_role, description, require_evidence, expected_version)
        )
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        rule_id = self._next_id(project, 'R')
        rule = {
            'id': rule_id,
            'trigger': trigger,
            'required_role': required_role,
            'description': description,
            'require_evidence': require_evidence,
            'enabled': True,
            'version': 1,
            'created_by': actor_id,
            'created_at': self._clock(),
            'updated_at': self._clock(),
        }
        project['progression_rules'][rule_id] = rule
        return self._finish(
            project, actor=actor_id, action='progression_rule.created',
            entity_type='progression_rule', entity_id=rule_id, reason=description,
            changes={'rule': rule}, command_id=command_id, fingerprint=fingerprint,
        )

    def update_progression_rule(self, actor_id, project_id, rule_id, *, required_role=None,
                               description=None, enabled=None, expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id, admin=True)
        rule = project.get('progression_rules', {}).get(rule_id)
        if rule is None:
            raise NotFound(f'unknown progression rule: {rule_id}')
        changes = {}
        if required_role is not None:
            required_role = _text(required_role, 'required_role')
            changes['required_role'] = {'from': rule['required_role'], 'to': required_role}
            rule['required_role'] = required_role
        if description is not None:
            description = _text(description, 'description')
            changes['description'] = {'from': rule['description'], 'to': description}
            rule['description'] = description
        if enabled is not None:
            if not isinstance(enabled, bool):
                raise ValidationError('enabled must be boolean')
            changes['enabled'] = {'from': rule['enabled'], 'to': enabled}
            rule['enabled'] = enabled
        if not changes:
            raise ValidationError('at least one rule field must change')
        fingerprint = self._fingerprint(('rule.update', rule_id, changes, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        rule['version'] += 1
        rule['updated_at'] = self._clock()
        return self._finish(
            project, actor=actor_id, action='progression_rule.updated',
            entity_type='progression_rule', entity_id=rule_id, changes=changes,
            command_id=command_id, fingerprint=fingerprint,
        )

    def _missing_submission_rules(self, project, deliverable_id):
        missing = []
        facts = [f for f in project['facts']
                 if f['entity_type'] == 'deliverable' and f['entity_id'] == deliverable_id]
        for rule in project.get('progression_rules', {}).values():
            if not rule.get('enabled') or rule.get('trigger') != 'submit_for_acceptance':
                continue
            role = rule['required_role']
            satisfied = any(
                role in self._member(project, fact['created_by']).get('roles', [])
                and (not rule.get('require_evidence') or bool(fact.get('evidence')))
                for fact in facts
            )
            if not satisfied:
                missing.append(rule)
        return missing

    def submit_for_acceptance(self, actor_id, project_id, deliverable_id, *, summary=None,
                              evidence=None, expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id)
        deliverable_id = _ident(deliverable_id, 'deliverable_id')
        deliverable = project['deliverables'].get(deliverable_id)
        if deliverable is None:
            raise NotFound(f'unknown deliverable: {deliverable_id}')
        if deliverable['status'] not in {'in_progress', 'changes_requested'}:
            raise VersionConflict(f'deliverable cannot be submitted from {deliverable["status"]}')
        summary = _text(summary, 'summary', required=False)
        if evidence is not None and not isinstance(evidence, list):
            raise ValidationError('evidence must be a list')
        fingerprint = self._fingerprint(('submit_acceptance', deliverable_id, summary, evidence, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        missing_rules = self._missing_submission_rules(project, deliverable_id)
        if missing_rules:
            descriptions = '；'.join(
                f"{rule['required_role']}: {rule['description']}" for rule in missing_rules
            )
            raise GovernanceError(f'提交验收未满足管理员配置的推进规则：{descriptions}')
        deliverable['status'] = 'in_review'
        deliverable['submitted_by'] = actor_id
        deliverable['submitted_at'] = self._clock()
        if summary or evidence:
            fact = {
                'id': self._next_id(project, 'F'),
                'entity_type': 'deliverable',
                'entity_id': deliverable_id,
                'summary': summary or 'submitted for acceptance',
                'evidence': evidence or [],
                'created_by': actor_id,
                'created_at': self._clock(),
            }
            project['facts'].append(fact)
        return self._finish(
            project, actor=actor_id, action='deliverable.submitted_for_acceptance',
            entity_type='deliverable', entity_id=deliverable_id,
            command_id=command_id, fingerprint=fingerprint,
        )

    def record_acceptance(self, actor_id, project_id, deliverable_id, decision, reason, *,
                          expected_version=None, command_id=None):
        project = self._project(project_id)
        member = self._member(project, actor_id)
        deliverable_id = _ident(deliverable_id, 'deliverable_id')
        deliverable = project['deliverables'].get(deliverable_id)
        if deliverable is None:
            raise NotFound(f'unknown deliverable: {deliverable_id}')
        is_admin = 'admin' in member.get('roles', [])
        if not is_admin and actor_id != deliverable.get('acceptor_id'):
            raise PermissionDenied('designated acceptor or administrator permission required')
        if decision not in ACCEPTANCE_DECISIONS:
            raise ValidationError('acceptance decision must be accepted or changes_requested')
        reason = _text(reason, 'reason')
        if deliverable['status'] != 'in_review':
            raise VersionConflict('deliverable must be in review before an acceptance decision')
        fingerprint = self._fingerprint(('acceptance', deliverable_id, decision, reason, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        deliverable['status'] = 'accepted' if decision == 'accepted' else 'changes_requested'
        deliverable['acceptance'] = {
            'decision': decision,
            'decided_by': actor_id,
            'decided_at': self._clock(),
            'reason': reason,
        }
        return self._finish(
            project, actor=actor_id, action=f'deliverable.{decision}', entity_type='deliverable',
            entity_id=deliverable_id, reason=reason,
            changes={'status': deliverable['status']}, command_id=command_id, fingerprint=fingerprint,
        )

    def create_task(self, actor_id, project_id, title, *, deliverable_id=None,
                    assignee_id=None, depends_on=None, expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id)
        title = _text(title, 'title')
        if deliverable_id is not None and deliverable_id not in project['deliverables']:
            raise NotFound(f'unknown deliverable: {deliverable_id}')
        if assignee_id is not None:
            self._member(project, assignee_id)
        depends_on = depends_on or []
        if not isinstance(depends_on, list) or any(x not in project['tasks'] for x in depends_on):
            raise ValidationError('depends_on must reference existing tasks')
        fingerprint = self._fingerprint((
            'create_task', title, deliverable_id, assignee_id, depends_on, expected_version,
        ))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        task_id = self._next_id(project, 'T')
        project['tasks'][task_id] = {
            'id': task_id,
            'deliverable_id': deliverable_id,
            'title': title,
            'assignee_id': assignee_id,
            'depends_on': sorted(set(depends_on)),
            'status': 'todo',
            'created_by': actor_id,
            'created_at': self._clock(),
        }
        return self._finish(
            project, actor=actor_id, action='task.created', entity_type='task',
            entity_id=task_id, changes={'title': title}, command_id=command_id,
            fingerprint=fingerprint, extra={'task_id': task_id},
        )

    def update_task_status(self, actor_id, project_id, task_id, status, *,
                           expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id)
        task_id = _ident(task_id, 'task_id')
        task = project['tasks'].get(task_id)
        if task is None:
            raise NotFound(f'unknown task: {task_id}')
        if status not in TASK_STATUSES:
            raise ValidationError(f'unknown task status: {status}')
        fingerprint = self._fingerprint(('task_status', task_id, status, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        before = task['status']
        task['status'] = status
        return self._finish(
            project, actor=actor_id, action='task.status_updated', entity_type='task',
            entity_id=task_id, changes={'before': before, 'after': status},
            command_id=command_id, fingerprint=fingerprint,
        )

    def add_task_dependency(self, actor_id, project_id, task_id, depends_on, *,
                            expected_version=None, command_id=None):
        project = self._project(project_id)
        self._member(project, actor_id)
        task_id = _ident(task_id, 'task_id')
        depends_on = _ident(depends_on, 'depends_on')
        task = project['tasks'].get(task_id)
        dependency = project['tasks'].get(depends_on)
        if task is None or dependency is None:
            raise NotFound('task or dependency does not exist')
        if task_id == depends_on:
            raise ValidationError('a task cannot depend on itself')
        if depends_on in task.get('depends_on', []):
            raise ValidationError('dependency already exists')
        if self._dependency_reaches(project['tasks'], depends_on, task_id):
            raise ValidationError('dependency would create a cycle')
        fingerprint = self._fingerprint(('task_dependency', task_id, depends_on, expected_version))
        duplicate, done = self._begin(project, expected_version, command_id, fingerprint)
        if done:
            return duplicate
        task.setdefault('depends_on', []).append(depends_on)
        return self._finish(
            project, actor=actor_id, action='task.dependency_added', entity_type='task',
            entity_id=task_id, changes={'depends_on': depends_on},
            command_id=command_id, fingerprint=fingerprint,
        )

    @staticmethod
    def _dependency_reaches(tasks, start, target):
        seen = set()
        pending = [start]
        while pending:
            current = pending.pop()
            if current == target:
                return True
            if current in seen or current not in tasks:
                continue
            seen.add(current)
            pending.extend(tasks[current].get('depends_on', []))
        return False

    def project_view(self, actor_id, project_id):
        project = self._project(project_id)
        self._member(project, actor_id)
        return deepcopy(project)

    def delivery_view(self, actor_id, project_id, deliverable_id):
        project = self._project(project_id)
        self._member(project, actor_id)
        deliverable_id = _ident(deliverable_id, 'deliverable_id')
        deliverable = project['deliverables'].get(deliverable_id)
        if deliverable is None:
            raise NotFound(f'unknown deliverable: {deliverable_id}')
        point = f'deliverable:{deliverable_id}:due_date'
        return {
            'commitment': {
                'deliverable_id': deliverable_id,
                'title': deliverable['title'],
                'stage_id': deliverable.get('stage_id'),
                'owner_id': deliverable.get('owner_id'),
                'acceptor_id': deliverable.get('acceptor_id'),
                'due_date': deliverable.get('due_date'),
                'criteria': deliverable.get('criteria'),
                'due_date_editor_ids': deliverable.get('due_date_editor_ids', []),
            },
            'facts': [
                deepcopy(fact) for fact in project['facts']
                if fact['entity_type'] == 'deliverable' and fact['entity_id'] == deliverable_id
            ],
            'management': {
                'status': deliverable['status'],
                'acceptance': deepcopy(deliverable.get('acceptance')),
                'submitted_by': deliverable.get('submitted_by'),
                'submitted_at': deliverable.get('submitted_at'),
                'due_date_control': deepcopy(project['control_points'].get(point, {'locked': False})),
                'pending_proposals': [
                    deepcopy(p) for p in project['proposals'].values()
                    if p['entity_id'] == deliverable_id and p['status'] == 'pending'
                ],
            },
        }
