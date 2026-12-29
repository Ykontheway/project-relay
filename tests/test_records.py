import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from relay.evidence import Invalid, capture
from relay.records import read_json, validate

ROOT = Path(__file__).resolve().parents[1] / 'examples/catalog'


class RecordsTest(unittest.TestCase):
    def setUp(self):
        self.doc = json.loads((ROOT / 'project.json').read_text(encoding='utf-8'))

    def check(self, **kw):
        return validate(self.doc, ROOT, **kw)

    def test_effective_scope(self):
        report = self.check(project='catalog')
        self.assertEqual(report['effective_decisions'], ['D1', 'D2'])
        self.assertEqual(report['baseline'], 'missing')
        self.assertEqual(report['pending_acceptance'], ['AC1', 'AC2', 'AC3'])
        self.assertEqual(self.doc['decisions'][1]['replaces'], 'D0')

    def test_dangling_ref_and_proposal_are_not_authority(self):
        for forbidden in ('D0', 'D3', 'unknown'):
            with self.subTest(forbidden=forbidden), self.assertRaises(Invalid):
                self.doc['acceptance'][0]['decisions'] = [forbidden]
                self.check()

    def test_orphan_source(self):
        self.doc['observations'][0]['evidence'] = ['missing']
        with self.assertRaisesRegex(Invalid, 'invalid evidence'):
            self.check()

    def test_duplicate_ids_across_kinds(self):
        self.doc['observations'][0]['id'] = 'S1'
        with self.assertRaisesRegex(Invalid, 'duplicate'):
            self.check()

    def test_replacement_cycle(self):
        self.doc['decisions'][0]['replaces'] = 'D1'
        self.doc['decisions'][1]['state'] = 'superseded'
        with self.assertRaisesRegex(Invalid, 'cycle'):
            self.check()

    def test_missing_successor(self):
        del self.doc['decisions'][1]['replaces']
        with self.assertRaisesRegex(Invalid, 'without successor'):
            self.check()

    def test_proposal_cannot_replace(self):
        self.doc['decisions'][-1]['replaces'] = 'D2'
        with self.assertRaisesRegex(Invalid, 'proposal'):
            self.check()

    def test_version_quote_span_and_file_checked(self):
        for key,bad in [('document_checksum', '0'*64), ('quote', 'wrong'), ('end_char', True),
                        ('start_char', -1), ('path', '../catalog-change.md'), ('path', 'sources/gone.md'),
                        ('unit_id', 'unversioned')]:
            original = self.doc['evidence'][0][key]
            with self.subTest(key=key), self.assertRaises(Invalid):
                self.doc['evidence'][0][key] = bad
                self.check()
            self.doc['evidence'][0][key] = original

    def test_baseline_and_project(self):
        with self.assertRaisesRegex(Invalid, 'wrong project'):
            self.check(project='other')
        with self.assertRaisesRegex(Invalid, 'missing Git baseline'):
            self.check(require_baseline=True)
        self.doc['baseline'] = {'repo': 'https://github.com/example/catalog', 'commit': 'main'}
        with self.assertRaisesRegex(Invalid, 'immutable'):
            self.check()

    def test_verify_checkout(self):
        with TemporaryDirectory() as tmp:
            def git(*args):
                return subprocess.check_output(['git','-C',tmp,*args], text=True).strip()
            git('init','-q')
            git('remote','add','origin','git@github.com:example/catalog.git')
            git('-c','user.name=Example','-c','user.email=example@localhost','-c','commit.gpgsign=false',
                'commit','-qm','test baseline','--allow-empty')
            commit = git('rev-parse','HEAD')
            self.doc['baseline'] = {'repo':'https://github.com/example/catalog','commit':commit}
            self.assertEqual(self.check()['baseline'], 'declared-not-checked')
            self.assertEqual(self.check(git_dir=tmp, require_baseline=True)['baseline'], 'matched-clean-checkout')
            self.doc['baseline']['repo'] += '-other'
            with self.assertRaisesRegex(Invalid,'repository'):
                self.check(git_dir=tmp)
            self.doc['baseline'].update(repo='https://github.com/example/catalog',commit='0'*40)
            with self.assertRaisesRegex(Invalid,'commit'):
                self.check(git_dir=tmp)
            self.doc['baseline']['commit'] = commit
            (Path(tmp)/'draft').write_text('pending')
            with self.assertRaisesRegex(Invalid,'local changes'):
                self.check(git_dir=tmp)

    def test_does_not_claim_acceptance(self):
        self.doc['acceptance'][0]['status'] = 'passed'
        with self.assertRaisesRegex(Invalid, 'pending'):
            self.check()

    def test_reject_duplicate_keys(self):
        with self.assertRaisesRegex(Invalid, 'duplicate JSON'):
            read_json(io.StringIO('{"state": "confirmed", "state": "proposed"}'))

    def test_cli_reports_errors_without_tracebacks(self):
        out = subprocess.run([sys.executable, '-m', 'relay', 'validate', str(ROOT/'project.json'),
                              '--require-baseline'], text=True, capture_output=True)
        self.assertEqual(out.returncode, 2)
        self.assertIn('missing Git baseline', out.stderr)
        self.assertNotIn('Traceback', out.stderr)

    def test_capture_rejects_ambiguous_or_inactive_evidence(self):
        for blocks in ([],[{},{}],[{'status':'stale'}],[{'status':'active'}]):
            with self.subTest(blocks=blocks), self.assertRaises(Invalid):
                capture({'blocks':blocks}, ROOT, 'sources/earlier.md', 'S2')

    @unittest.skipUnless(shutil.which('knowledge'), 'requires Knowledge core CLI')
    def test_real_knowledge_roundtrip(self):
        from examples.catalog.rebind import rebuild
        new = rebuild()
        self.assertEqual(validate(new, ROOT), self.check())
        for pin in new['evidence']:
            old = next(p for p in self.doc['evidence'] if p['id'] == pin['id'])
            self.assertEqual((old['quote'],old['document_checksum']), (pin['quote'],pin['document_checksum']))
            self.assertNotIn('source_uri', pin)
            self.assertFalse(Path(pin['path']).is_absolute())
