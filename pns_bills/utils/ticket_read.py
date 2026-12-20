# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""What the photo reader said about a ticket: a kind, then the printed facts.

Reading the JSON object itself is :mod:`capture_read`, shared by every kind.
"""
import json
import re
import unicodedata

from odoo.addons.pns_secretary.utils.capture_read import bare_json, context_body, first_object

TICKET_KINDS = (
    'comida', 'combustible', 'peaje', 'taller',
    'parking', 'hotel', 'material', 'multa', 'pago', 'otro',
)
_KIND_ALIAS = {
    'infraccion': 'multa',
    'sancion': 'multa',
    'datafono': 'pago',
    'terminal': 'pago',
}
# Printed on a card slip and on nothing else the reader is asked for.
_SLIP_KEYS = ('tarjeta', 'tvp', 'sn', 'medio', 'debito_credito')
#: Labeled facts the model used to dump on the kind line, after the word pago.
_LABELED = re.compile(r'([A-Za-z][\w]*)\s*:')
#: The context that says what the photo reader is for and what it returns.
SCAN_CONTEXT_CODE = 'bill_ticket_reading'


def scan_instruction(content, subkinds=None, language=''):
    """The reader's instruction: the context body, then the kinds the code files by.

    ``subkinds`` is what the tickets already say, ``{kind: [subkind, …]}``:
    the reader repeats one when it fits, so one thing keeps one spelling.
    ``language`` is the language the reader writes a subkind in. There is
    no list of subkinds in this module; the reader names them from the paper.

    Empty when there is no body. The reader does not run on a text this
    module made up.
    """
    body = context_body(content)
    if not body:
        return ''
    parts = [body, 'Kinds: %s.' % ', '.join(TICKET_KINDS)]
    used = '; '.join(
        '%s: %s' % (kind, ', '.join(names))
        for kind, names in sorted((subkinds or {}).items()) if names
    )
    if used:
        parts.append('Subkinds in use: %s.' % used)
    if language:
        parts.append('Subkind language: %s.' % language)
    return '\n\n'.join(parts)


def _plain_token(raw):
    token = (raw or '').strip().lower().strip('.:`*_# \t"\'')
    return ''.join(
        char for char in unicodedata.normalize('NFD', token)
        if unicodedata.category(char) != 'Mn'
    )


def _kind_token(raw):
    """The first line, without accents. A fine by any of its names is multa."""
    token = _plain_token(raw)
    found = _KIND_ALIAS.get(token, token)
    if found in TICKET_KINDS:
        return found
    word = token.split(' ', 1)[0] if token else ''
    found = _KIND_ALIAS.get(word, word)
    if found in TICKET_KINDS:
        return found
    return token


def peel_ticket_kind(text):
    """A leading kind token is for the file name, not part of the ticket."""
    if not isinstance(text, str):
        return '', text or ''
    lines = text.splitlines()
    if not lines:
        return '', text
    token = _kind_token(lines[0])
    if token not in TICKET_KINDS:
        return '', text
    rest = lines[1:]
    if rest and not rest[0].strip():
        rest = rest[1:]
    return token, '\n'.join(rest).strip()


def _open_tail(tail):
    """True when another sheet started and its object did not close."""
    rest = (tail or '').strip()
    if rest.startswith('```'):
        rest = rest[3:].strip()
    if not rest:
        return False
    brace = rest.find('{')
    if brace < 0:
        token = _kind_token(rest.splitlines()[0])
        return token in TICKET_KINDS
    try:
        parsed, end = json.JSONDecoder().raw_decode(rest[brace:])
    except (ValueError, TypeError):
        return True
    if not isinstance(parsed, dict):
        return True
    return _open_tail(rest[brace + end:])


def unfinished_object(text):
    """True when a `{` is there and does not parse, or a later sheet is cut off."""
    raw = bare_json(text)
    start = raw.find('{')
    if start < 0:
        return False
    try:
        parsed, end = json.JSONDecoder().raw_decode(raw[start:])
    except (ValueError, TypeError):
        return True
    if not isinstance(parsed, dict):
        return True
    return _open_tail(raw[start + end:])


def _facts_on_kind_line(line):
    """Labeled ``key: value`` after the kind word. The JSON is the real home."""
    text = (line or '').strip()
    if not text:
        return {}
    bits = text.split(None, 1)
    if not bits:
        return {}
    body = bits[1] if (
        _kind_token(bits[0]) in TICKET_KINDS and len(bits) > 1
    ) else text
    found = list(_LABELED.finditer(body))
    if not found:
        return {}
    out = {}
    for index, match in enumerate(found):
        key = match.group(1).strip().lower()
        start = match.end()
        end = found[index + 1].start() if index + 1 < len(found) else len(body)
        value = body[start:end].strip()
        if key and value:
            out[key] = value
    if out.get('tpv') and not out.get('tvp'):
        out['tvp'] = out['tpv']
    return out


def _kind_of(fields):
    if not isinstance(fields, dict):
        return ''
    token = _kind_token(str(fields.get('kind') or ''))
    if token in TICKET_KINDS:
        return token
    if any(str(fields.get(key) or '').strip() for key in _SLIP_KEYS):
        return 'pago'
    return ''


def ticket_amounts(base, iva, printed):
    """Base, tax and the amount to pay.

    ``printed`` is the total when the paper has one, and None when it does
    not. Zero is a total. With no total, the amount to pay is the base plus
    the tax. A missing base with a total uses that total as the base.
    """
    base = float(base or 0.0)
    iva = float(iva or 0.0)
    if not base and printed:
        base = float(printed)
    total = base + iva if printed is None else float(printed)
    return base, iva, total


def closest_percent(rate, percents, limit=0.5):
    """The listed percent nearest to ``rate``, when it is inside ``limit``.

    A computed 9.99 is the company's 10. A rate half a point away is not
    a match. Equal distances keep the first one.
    """
    best = None
    gap = float(limit)
    for amount in percents:
        try:
            diff = abs(float(amount) - float(rate))
        except (TypeError, ValueError):
            continue
        if diff < gap:
            best = float(amount)
            gap = diff
    return best


def peel_ticket_readings(text):
    """One ``(kind, fields)`` per whole sheet, the top sheet first.

    A photo of one sheet is a list of one. The chat and a PDF file keep
    that first pair.
    """
    readings = []
    rest = text if isinstance(text, str) else ''
    seen = 0
    while rest.strip() and seen < 8:
        seen += 1
        kind, fields, tail = peel_ticket_payload(rest)
        if not isinstance(fields, dict) or not fields:
            break
        readings.append((kind, fields))
        nxt = (tail or '').strip()
        if not nxt or nxt == rest.strip():
            break
        rest = nxt
    return readings


def peel_ticket_payload(text):
    """Kind, then one JSON object, then whatever follows that sheet."""
    kind, rest = peel_ticket_kind(text)
    extra = {}
    if kind and isinstance(text, str):
        first = (text.splitlines() or [''])[0]
        extra = _facts_on_kind_line(first)
    fields, tail = first_object(rest if kind else (text or ''))
    merged = dict(extra)
    if isinstance(fields, dict):
        merged.update(fields)
    if merged.get('tpv') and not merged.get('tvp'):
        merged['tvp'] = merged['tpv']
    if not str(merged.get('medio') or '').strip():
        leftover = str(merged.get('debito_credito') or '').strip()
        if leftover:
            merged['medio'] = leftover
    if 'debito_credito' in merged:
        merged.pop('debito_credito', None)
    if not kind:
        kind = _kind_of(merged)
    return kind, merged if merged else fields, tail
