"""M1 record invariants. Validation is read-only, not an approval operation."""
import json
import re
import subprocess
from .evidence import Invalid, verify_pin


def read_json(stream):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise Invalid(f'duplicate JSON key: {key}')
            result[key] = value
        return result
    return json.load(stream, object_pairs_hook=unique)


def text(row, key):
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        raise Invalid(f'{row.get("id", "record")}: missing or invalid {key}')
    return value


def refs(row, key, allowed):
    values = row.get(key)
    if not isinstance(values, list) or not values or not all(isinstance(v, str) for v in values):
        raise Invalid(f'{row["id"]}: expected nonempty {key} list')
    if len(set(values)) != len(values) or any(v not in allowed for v in values):
        raise Invalid(f'{row["id"]}: invalid {key}: {values}')


def git_at(directory, *args):
    p = subprocess.run(['git', '-C', str(directory), *args], capture_output=True, text=True)
    if p.returncode:
        raise Invalid('Git baseline could not be resolved in the supplied checkout')
    return p.stdout.strip()


def repo_slug(url):
    match = re.fullmatch(r'(?:https://github\.com/|git@github\.com:)([\w.-]+/[\w.-]+?)(?:\.git)?/?', url)
    return match.group(1).casefold() if match else None


def validate(doc, root, *, project=None, git_dir=None, require_baseline=False):
    if not isinstance(doc, dict) or type(doc.get('format')) is not int or doc['format'] != 1:
        raise Invalid('unsupported record format')
    name = text(doc, 'project')
    if project is not None and name != project:
        raise Invalid('wrong project')
    if 'baseline' not in doc:
        raise Invalid('baseline must be explicitly set (null if unknown)')
    baseline = doc['baseline']
    status = 'missing'
    if baseline is not None:
        if not isinstance(baseline, dict) or not repo_slug(text(baseline, 'repo')):
            raise Invalid('expected a GitHub repository URL in baseline')
        commit = text(baseline, 'commit')
        if not re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}', commit):
            raise Invalid('expected a full immutable Git commit id')
        status = 'declared-not-checked'
        if git_dir:
            if repo_slug(git_at(git_dir, 'remote', 'get-url', 'origin')) != repo_slug(baseline['repo']):
                raise Invalid('wrong baseline repository')
            if git_at(git_dir, 'rev-parse', 'HEAD^{commit}') != commit:
                raise Invalid('wrong baseline commit')
            if git_at(git_dir, 'status', '--porcelain', '--untracked-files=normal'):
                raise Invalid('baseline checkout has local changes')
            status = 'matched-clean-checkout'
    elif require_baseline or git_dir:
        raise Invalid('missing Git baseline')
    if require_baseline and status != 'matched-clean-checkout':
        raise Invalid('a clean --git-dir checkout is required to verify the baseline')

    tables = {}
    seen = set()
    for group in ('evidence', 'goals', 'observations', 'decisions', 'acceptance'):
        rows = doc.get(group)
        if not isinstance(rows, list) or not rows:
            raise Invalid(f'{group}: expected a nonempty array')
        table = tables[group] = {}
        for row in rows:
            if not isinstance(row, dict):
                raise Invalid(f'{group}: expected an object')
            ident = text(row, 'id')
            if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', ident) or ident in seen:
                raise Invalid(f'duplicate or invalid ID: {ident}')
            seen.add(ident)
            table[ident] = row
    for pin in tables['evidence'].values():
        verify_pin(pin, root)
    for group in ('goals', 'observations', 'decisions'):
        for row in tables[group].values():
            text(row, 'summary')
            refs(row, 'evidence', tables['evidence'])
            if group == 'goals':
                text(row, 'owner')
                text(row, 'non_goal')
            elif text(row, 'goal') not in tables['goals']:
                raise Invalid(f'{row["id"]}: unknown goal')

    decisions = tables['decisions']
    replaced = set()
    edges = {}
    for key, row in decisions.items():
        state = text(row, 'state')
        if state not in ('proposed', 'confirmed', 'superseded'):
            raise Invalid(f'{key}: unknown decision state')
        if state != 'proposed':
            text(row, 'confirmed_by')
            text(row, 'reason')
        elif 'confirmed_by' in row or 'replaces' in row:
            raise Invalid(f'{key}: proposal cannot authorize a change')
        if 'replaces' in row:
            old = text(row, 'replaces')
            if old not in decisions or decisions[old]['goal'] != row['goal'] or decisions[old].get('state') != 'superseded' or old in replaced:
                raise Invalid(f'{key}: invalid replacement {old}')
            replaced.add(old)
            edges[key] = old
    for key, row in decisions.items():
        if row['state'] == 'superseded' and key not in replaced:
            raise Invalid(f'{key}: superseded without successor')
        path = set()
        node = key
        while node in edges:
            if node in path:
                raise Invalid(f'{key}: replacement cycle')
            path.add(node)
            node = edges[node]
    active = sorted(k for k, r in decisions.items() if r['state'] == 'confirmed')
    for row in tables['acceptance'].values():
        text(row, 'input')
        text(row, 'expected')
        refs(row, 'decisions', active)
        if row.get('status') != 'pending':
            raise Invalid(f'{row["id"]}: M1 records expectations only; status must be pending')
    return dict(project=name, baseline=status, effective_decisions=active,
                observations=len(tables['observations']), evidence=len(tables['evidence']),
                pending_acceptance=list(tables['acceptance']))
