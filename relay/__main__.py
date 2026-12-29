import argparse
import json
from pathlib import Path
import sys
from .evidence import capture
from .records import read_json, validate


def main():
    ap = argparse.ArgumentParser(prog='python -m relay')
    sub = ap.add_subparsers(dest='cmd', required=True)
    check = sub.add_parser('validate', help='validate a local project snapshot')
    check.add_argument('file', type=Path)
    check.add_argument('--project', help='assert expected project identity')
    check.add_argument('--git-dir', type=Path, help='check origin, HEAD and clean worktree')
    check.add_argument('--require-baseline', action='store_true')
    cap = sub.add_parser('capture', help='read one Knowledge context JSON packet from stdin')
    cap.add_argument('--root', type=Path, required=True)
    cap.add_argument('--path', required=True, help='normalized text mirror under --root')
    cap.add_argument('--id', required=True)
    args = ap.parse_args()
    try:
        if args.cmd == 'capture':
            result = capture(read_json(sys.stdin), args.root, args.path, args.id)
        else:
            with args.file.open(encoding='utf-8') as f:
                result = validate(read_json(f), args.file.parent, project=args.project,
                                  git_dir=args.git_dir, require_baseline=args.require_baseline)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'relay: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
