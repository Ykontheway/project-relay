import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.request import Request, urlopen

from relay.api import dispatch
from relay.coordination import actor_workbench, explain_event, project_dashboard
from relay.demo import build_demo_workspace
from relay.governance import GovernanceError, PermissionDenied
from relay.server import create_server


class CoordinationTest(unittest.TestCase):
    def setUp(self):
        self.ws = build_demo_workspace()
        self.project = self.ws.state['projects']['catalog']
        self.filters_id = self._deliverable_id('多标签筛选')
        self.export_id = self._deliverable_id('导出行为保持不变')
        self.proposal_id = next(iter(self.project['proposals']))

    def _deliverable_id(self, title):
        return next(did for did, item in self.project['deliverables'].items() if item['title'] == title)

    def test_workbench_routes_decisions_and_acceptance_without_auto_accepting(self):
        alice = actor_workbench(self.ws, 'alice')
        carol = actor_workbench(self.ws, 'carol')
        bob = actor_workbench(self.ws, 'bob')

        carol_kinds = {i['kind'] for i in carol['needs_me']}
        decision = next(i for i in alice['needs_me'] if i['kind'] == 'decision')
        acceptance = next(i for i in carol['needs_me'] if i['kind'] == 'acceptance')
        self.assertEqual(decision['deliverable_id'], self.export_id)
        self.assertEqual(acceptance['deliverable_id'], self.filters_id)
        self.assertIn('acceptance', carol_kinds)
        self.assertFalse(any(i['kind'] == 'acceptance' for i in bob['needs_me']))

        dashboard = project_dashboard(self.ws, 'carol', 'catalog')
        review = next(d for d in dashboard['deliverables'] if d['commitment']['deliverable_id'] == self.filters_id)
        self.assertEqual(review['management']['status'], 'in_review')
        self.assertIsNone(review['management']['acceptance'])
        self.assertTrue(review['facts'])

    def test_fact_impact_does_not_become_acceptance(self):
        result = dispatch(self.ws, 'bob', 'add_fact', {
            'project_id': 'catalog',
            'entity_type': 'deliverable',
            'entity_id': self.export_id,
            'summary': '补充一条不改变状态的排查事实',
        })
        impact = explain_event(self.ws, 'catalog', result['event_id'])
        self.assertFalse(impact['requires_human'])
        self.assertIn('显式提交验收', impact['next_actions'][0]['hint'])
        view = self.ws.delivery_view('alice', 'catalog', self.export_id)
        self.assertNotEqual(view['management']['status'], 'accepted')

    def test_admin_rule_blocks_submission_until_qualified_evidence_exists(self):
        with self.assertRaises(GovernanceError):
            dispatch(self.ws, 'bob', 'submit_for_acceptance', {
                'project_id': 'catalog', 'deliverable_id': self.export_id,
                'summary': '没有 QA 证据也尝试提交',
            })

        dispatch(self.ws, 'carol', 'add_fact', {
            'project_id': 'catalog', 'entity_type': 'deliverable',
            'entity_id': self.export_id, 'summary': 'QA 复验完成但未挂证据',
        })
        with self.assertRaises(GovernanceError):
            dispatch(self.ws, 'bob', 'submit_for_acceptance', {
                'project_id': 'catalog', 'deliverable_id': self.export_id,
            })

        dispatch(self.ws, 'carol', 'add_fact', {
            'project_id': 'catalog', 'entity_type': 'deliverable',
            'entity_id': self.export_id, 'summary': 'QA 复验通过',
            'evidence': ['qa-checklist:export'],
        })
        result = dispatch(self.ws, 'bob', 'submit_for_acceptance', {
            'project_id': 'catalog', 'deliverable_id': self.export_id,
        })
        self.assertEqual(result['version'], self.ws.state['projects']['catalog']['version'])

    def test_rule_can_be_disabled_and_current_version_is_enforced(self):
        rule_id = next(iter(self.project['progression_rules']))
        dispatch(self.ws, 'alice', 'update_progression_rule', {
            'project_id': 'catalog', 'rule_id': rule_id, 'enabled': False,
        })
        deliverable_id = self.ws.add_deliverable(
            'alice', 'catalog', '关闭规则后的交付物', owner_id='bob', acceptor_id='carol',
        )['deliverable_id']
        result = dispatch(self.ws, 'bob', 'submit_for_acceptance', {
            'project_id': 'catalog', 'deliverable_id': deliverable_id,
        })
        self.assertTrue(result['event_id'])

    def test_locked_proposal_requires_admin_and_approval_updates_dashboard(self):
        with self.assertRaises(PermissionDenied):
            dispatch(self.ws, 'bob', 'decide_proposal', {
                'project_id': 'catalog', 'proposal_id': self.proposal_id,
                'decision': 'approved', 'reason': '研发不能自批',
            })

        response_result = dispatch(self.ws, 'alice', 'decide_proposal', {
            'project_id': 'catalog', 'proposal_id': self.proposal_id,
            'decision': 'approved', 'reason': '确认顺延',
        })
        impact = explain_event(self.ws, 'catalog', response_result['event_id'])
        self.assertEqual(impact['headline'], '提议已获批准并生效')
        self.assertEqual(
            self.ws.delivery_view('bob', 'catalog', self.export_id)['commitment']['due_date'],
            '2027-01-15',
        )

    def test_http_demo_api_persists_acceptance(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / 'workspace.json'
            server = create_server(data, host='127.0.0.1', port=0, demo=True)
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_address[1]}'
            try:
                with urlopen(f'{base}/api/workbench?actor=carol') as resp:
                    payload = json.loads(resp.read())
                self.assertTrue(payload['ok'])
                acceptance = next(i for i in payload['workbench']['needs_me'] if i['kind'] == 'acceptance')
                deliverable_id = acceptance['deliverable_id']

                req = Request(
                    f'{base}/api/commands', method='POST',
                    data=json.dumps({
                        'actor': 'carol', 'command': 'record_acceptance',
                        'payload': {
                            'project_id': 'catalog', 'deliverable_id': deliverable_id,
                            'decision': 'accepted', 'reason': '复验通过',
                        },
                    }).encode(),
                    headers={'Content-Type': 'application/json'},
                )
                with urlopen(req) as resp:
                    accepted = json.loads(resp.read())
                self.assertTrue(accepted['ok'])
                dashboard = accepted['dashboard']
                item = next(d for d in dashboard['deliverables'] if d['commitment']['deliverable_id'] == deliverable_id)
                self.assertEqual(item['management']['status'], 'accepted')
                self.assertEqual(item['management']['acceptance']['decided_by'], 'carol')
                self.assertTrue(data.exists())

                with urlopen(base + '/') as resp:
                    html = resp.read().decode('utf-8')
                self.assertIn('Project Relay', html)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


if __name__ == '__main__':
    unittest.main()
