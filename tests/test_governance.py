import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from relay.governance import (
    GovernanceError,
    PermissionDenied,
    ProjectWorkspace,
    ValidationError,
    VersionConflict,
)


class GovernanceTest(unittest.TestCase):
    def setUp(self):
        self.ticks = iter(['2026-12-29T10:00:00+00:00'] * 100)
        self.ws = ProjectWorkspace(clock=lambda: next(self.ticks))
        self.ws.create_project('alice', 'A', '协作项目 A')
        self.ws.create_project('bob', 'B', '协作项目 B')
        self.ws.add_member('bob', 'B', 'alice', ['tester'])

    def test_projects_are_isolated_and_roles_are_scoped(self):
        a = self.ws.project_view('alice', 'A')
        b = self.ws.project_view('alice', 'B')
        self.assertEqual(a['goal'], None)
        self.assertEqual(a['current_stage_id'], None)
        self.assertEqual(a['members']['alice']['roles'], ['admin'])
        self.assertEqual(b['members']['alice']['roles'], ['tester'])

        with self.assertRaises(PermissionDenied):
            self.ws.lock_control_point('alice', 'B', 'project:goal', '不应跨项目获得管理权')
        with self.assertRaises(PermissionDenied):
            self.ws.set_member_roles('alice', 'B', 'bob', ['admin'])
        with self.assertRaises(PermissionDenied):
            self.ws.add_stage('alice', 'B', '未经授权的阶段')
        with self.assertRaises(GovernanceError):
            self.ws.project_view('alice', 'missing')

        self.ws.remove_member('bob', 'B', 'alice')
        with self.assertRaises(PermissionDenied):
            self.ws.project_view('alice', 'B')

    def test_last_admin_cannot_be_removed(self):
        with self.assertRaisesRegex(ValidationError, 'at least one active administrator'):
            self.ws.remove_member('alice', 'A', 'alice')
        self.ws.add_member('alice', 'A', 'bob', ['admin'])
        self.ws.remove_member('alice', 'A', 'alice')
        self.assertEqual(self.ws.project_view('bob', 'A')['members']['alice']['status'], 'removed')

    def test_dynamic_due_date_lock_allows_facts_and_proposals_but_not_direct_edit(self):
        self.ws.add_member('alice', 'A', 'bob', ['developer'])
        self.ws.add_member('alice', 'A', 'carol', ['acceptor'])
        stage1 = self.ws.add_stage('alice', 'A', '探索期')['stage_id']
        stage2 = self.ws.add_stage('alice', 'A', '交验期')['stage_id']
        self.ws.set_current_stage('alice', 'A', stage1)
        did = self.ws.add_deliverable(
            'alice', 'A', '多标签筛选', owner_id='bob', acceptor_id='carol',
            due_date='2027-01-10', criteria='支持并集筛选且导出不变',
        )['deliverable_id']

        # Before the control point is locked, the designated owner can move the date.
        self.ws.update_due_date('bob', 'A', did, '2027-01-12', reason='联调评估后调整')
        self.ws.set_current_stage('alice', 'A', stage2)
        self.ws.lock_control_point(
            'alice', 'A', f'deliverable:{did}:due_date', '进入交验期，日期需管理员确认',
            stage_id=stage2,
        )

        # Stage changes and facts do not unlock the point or become acceptance decisions.
        self.ws.add_fact('bob', 'A', 'deliverable', did, '筛选接口联调通过', evidence=['SRC-1'])
        with self.assertRaises(PermissionDenied):
            self.ws.update_due_date('bob', 'A', did, '2027-01-15')

        proposal = self.ws.propose_due_date(
            'bob', 'A', did, '2027-01-16', '依赖接口延期，申请顺延',
        )['proposal_id']
        view_before = self.ws.delivery_view('alice', 'A', did)
        self.assertEqual(view_before['commitment']['due_date'], '2027-01-12')
        self.assertEqual(view_before['management']['pending_proposals'][0]['id'], proposal)
        self.assertTrue(view_before['management']['due_date_control']['locked'])

        # A rejected proposal does not change the commitment.
        rejected = self.ws.propose_due_date('bob', 'A', did, '2027-01-20', '更大范围延期')['proposal_id']
        self.ws.decide_proposal('alice', 'A', rejected, 'rejected', '本期不接受该范围延期')
        self.assertEqual(self.ws.delivery_view('alice', 'A', did)['commitment']['due_date'], '2027-01-12')

        # Admin approval is an explicit human decision and records the resulting version.
        approved = self.ws.decide_proposal(
            'alice', 'A', proposal, 'approved', '确认接口依赖延期，接受新日期',
        )
        view_after = self.ws.delivery_view('bob', 'A', did)
        self.assertEqual(view_after['commitment']['due_date'], '2027-01-16')
        self.assertEqual(view_after['management']['pending_proposals'], [])
        self.assertEqual(approved['version'], self.ws.project_view('alice', 'A')['version'])

        # Explicit unlock restores ordinary editing; old proposals are not auto-approved.
        lingering = self.ws.propose_due_date('bob', 'A', did, '2027-01-18', '等待解锁后讨论')['proposal_id']
        self.ws.unlock_control_point('alice', 'A', f'deliverable:{did}:due_date', '交验完成，恢复协作编辑')
        self.ws.update_due_date('bob', 'A', did, '2027-01-17')
        self.assertEqual(self.ws.project_view('alice', 'A')['proposals'][lingering]['status'], 'pending')

        lock_events = [e for e in self.ws.project_view('alice', 'A')['events'] if e['action'].startswith('control.')]
        self.assertEqual([e['action'] for e in lock_events], ['control.locked', 'control.unlocked'])
        self.assertEqual(lock_events[0]['changes']['stage_id'], stage2)

    def test_stale_version_and_duplicate_command_are_explicit(self):
        self.ws.add_member('alice', 'A', 'bob', ['developer'])
        did = self.ws.add_deliverable('alice', 'A', '示例交付物', owner_id='bob')['deliverable_id']
        current = self.ws.project_view('alice', 'A')['version']
        self.ws.add_fact('bob', 'A', 'deliverable', did, '第一次更新')

        with self.assertRaisesRegex(VersionConflict, 'version changed'):
            self.ws.update_due_date('bob', 'A', did, '2027-02-01', expected_version=current)

        before = self.ws.project_view('alice', 'A')
        first = self.ws.add_fact(
            'bob', 'A', 'deliverable', did, '幂等事实', command_id='fact-cmd-1',
        )
        second = self.ws.add_fact(
            'bob', 'A', 'deliverable', did, '幂等事实', command_id='fact-cmd-1',
        )
        after = self.ws.project_view('alice', 'A')
        self.assertEqual(first, second)
        self.assertEqual(after['version'], before['version'] + 1)
        self.assertEqual(len([f for f in after['facts'] if f['summary'] == '幂等事实']), 1)

        with self.assertRaisesRegex(VersionConflict, 'different input'):
            self.ws.add_fact('bob', 'A', 'deliverable', did, '不同内容', command_id='fact-cmd-1')

    def test_facts_and_task_completion_do_not_become_acceptance(self):
        self.ws.add_member('alice', 'A', 'bob', ['developer'])
        self.ws.add_member('alice', 'A', 'carol', ['acceptor'])
        did = self.ws.add_deliverable(
            'alice', 'A', '筛选能力', owner_id='bob', acceptor_id='carol', criteria='验收用例通过',
        )['deliverable_id']
        tid = self.ws.create_task('bob', 'A', '实现筛选', deliverable_id=did)['task_id']

        self.ws.add_fact('bob', 'A', 'deliverable', did, '自动化测试已通过')
        self.ws.update_task_status('bob', 'A', tid, 'done')
        view = self.ws.delivery_view('carol', 'A', did)
        self.assertEqual(view['management']['status'], 'in_progress')
        self.assertIsNone(view['management']['acceptance'])

        with self.assertRaisesRegex(VersionConflict, 'must be in review'):
            self.ws.record_acceptance('carol', 'A', did, 'accepted', '提前签收')

        self.ws.submit_for_acceptance('bob', 'A', did, summary='已完成并提交复验')
        accepted = self.ws.record_acceptance('carol', 'A', did, 'accepted', '按验收标准通过')
        final = self.ws.delivery_view('bob', 'A', did)
        self.assertEqual(final['management']['status'], 'accepted')
        self.assertEqual(final['management']['acceptance']['decided_by'], 'carol')
        self.assertEqual(accepted['action'], 'deliverable.accepted')

    def test_locked_project_goal_requires_admin_reason_and_task_cycles_are_rejected(self):
        self.ws.lock_control_point('alice', 'A', 'project:goal', '目标进入冻结期')
        with self.assertRaisesRegex(ValidationError, 'requires a reason'):
            self.ws.update_project_goal('alice', 'A', '未经说明的新目标')
        result = self.ws.update_project_goal('alice', 'A', '经负责人确认的新目标', reason='季度方向调整')
        self.assertEqual(result['version'], 3)

        t1 = self.ws.create_task('alice', 'A', '任务一')['task_id']
        t2 = self.ws.create_task('alice', 'A', '任务二')['task_id']
        self.ws.add_task_dependency('alice', 'A', t1, t2)
        with self.assertRaisesRegex(ValidationError, 'cycle'):
            self.ws.add_task_dependency('alice', 'A', t2, t1)

    def test_workspace_persists_and_reloads_with_audit_history(self):
        self.ws.create_project('alice', 'C', '持久化项目')
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'nested' / 'workspace.json'
            self.ws.save(path)
            loaded = ProjectWorkspace.load(path)
            self.assertEqual(loaded.project_view('alice', 'C')['name'], '持久化项目')
            self.assertEqual(loaded.project_view('alice', 'C')['events'][0]['action'], 'project.created')
            raw = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(raw['format'], 1)


if __name__ == '__main__':
    unittest.main()
