"""Portable subset of a Knowledge 0.1.0 citation; never copy host locators."""
from hashlib import sha256
from pathlib import Path
import re
from uuid import UUID


class Invalid(ValueError):
    pass


def verify_pin(pin, root):
    if not isinstance(pin, dict):
        raise Invalid('evidence pin must be an object')
    for key in ('citation_id', 'source_id', 'document_id', 'unit_id'):
        try:
            UUID(str(pin.get(key)))
        except ValueError as exc:
            raise Invalid(f'invalid Knowledge {key}') from exc
    path = pin.get('path')
    if not isinstance(path, str) or not path or Path(path).is_absolute():
        raise Invalid('expected relative evidence path')
    root = Path(root).resolve()
    source = (root / path).resolve()
    if not source.is_relative_to(root) or not source.is_file():
        raise Invalid(f'missing or external evidence: {path}')
    # An offline mirror is the normalized text exported from Knowledge (LF, UTF-8).
    text = source.read_text(encoding='utf-8-sig')
    checksum = sha256(text.encode('utf-8')).hexdigest()
    if checksum != pin.get('document_checksum'):
        raise Invalid(f'{path}: document version mismatch')
    start, end = pin.get('start_char'), pin.get('end_char')
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text):
        raise Invalid(f'{path}: invalid character range')
    if text[start:end] != pin.get('quote'):
        raise Invalid(f'{path}: exact quote mismatch')


def capture(packet, root, path, evidence_id):
    """Project one explicit active match. Never guess among candidates."""
    blocks = packet.get('blocks') if isinstance(packet, dict) else None
    if not isinstance(blocks, list) or len(blocks) != 1:
        raise Invalid('capture requires exactly one Knowledge context block')
    block = blocks[0]
    if not isinstance(block, dict) or block.get('status') != 'active':
        raise Invalid('expected an active Knowledge block')
    try:
        c = block['citation']
        pin = {k: c[k] for k in ('source_id', 'document_id', 'quote', 'start_char', 'end_char')}
        pin.update(id=evidence_id, path=path, citation_id=c['id'], unit_id=c['knowledge_unit_id'],
                   document_checksum=c['metadata']['document_checksum'])
        if pin['document_checksum'] != block['document_checksum']:
            raise Invalid('conflicting document checksums')
    except (KeyError, TypeError) as exc:
        raise Invalid('invalid Knowledge context payload') from exc
    if not isinstance(evidence_id, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', evidence_id):
        raise Invalid('invalid evidence id')
    verify_pin(pin, root)
    return pin
