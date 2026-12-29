"""Rebuild demo citations in a fresh temporary Knowledge DB; output to stdout.

Run from the repository root with `python3 -m examples.catalog.rebind`.
This probes the installed Knowledge CLI. Do not use private libraries or archives.
"""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from relay.evidence import capture
from relay.records import read_json, validate

ROOT = Path(__file__).resolve().parent
SOURCES = [('S1', 'observation'), ('S2', 'earlier'), ('S3', 'confirmed'), ('S4', 'proposed')]


def rebuild():
    with (ROOT / 'project.json').open(encoding='utf-8') as f:
        record = read_json(f)
    record['evidence'] = []
    with TemporaryDirectory() as tmp:
        db = str(Path(tmp) / 'demo.db')
        subprocess.run(['knowledge', 'import', str(ROOT / 'sources'), '-d', db],
                       check=True, stdout=subprocess.DEVNULL)
        for ident, label in SOURCES:
            out = subprocess.check_output(['knowledge', 'context', 'Catalog' + label.title(),
                                           '-d', db, '--json'], text=True)
            record['evidence'].append(capture(json.loads(out), ROOT, f'sources/{label}.md', ident))
    validate(record, ROOT)
    return record


if __name__ == '__main__':
    print(json.dumps(rebuild(), ensure_ascii=False, indent=2))
