# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""Tax ids printed on a ticket, whatever the label is called.

The reading names the field after the words on the paper (``nif``,
``cif_destinatario``, …). The shape of the value is what makes it a
candidate. Which of those candidates is this company's is a later choice.
"""
import re

# A Spanish tax id, with the separators a ticket prints between the
# characters. The country prefix is optional. It stands on its own: nine
# characters cut out of a longer code (a card application id) are not one.
_TOKEN = re.compile(
    r'(?<![0-9A-Za-z])'
    r'(?:ES[\s.\-]*)?'
    r'(?:'
    r'[A-HJ-NP-SUVW](?:[\s.\-]?\d){7}[\s.\-]?[A-Z0-9]'
    r'|\d(?:[\s.\-]?\d){7}[\s.\-]?[A-Z]'
    r'|[XYZ](?:[\s.\-]?\d){7}[\s.\-]?[A-Z]'
    r')'
    r'(?![0-9A-Za-z])',
    re.IGNORECASE,
)
_KEY = re.compile(
    r'^(?:[A-Z]\d{7}[A-Z0-9]|\d{8}[A-Z]|[XYZ]\d{7}[A-Z])$'
)


def _key(value):
    raw = re.sub(r'[^0-9A-Za-z]', '', str(value or '')).upper()
    if raw.startswith('ES') and len(raw) > 2:
        raw = raw[2:]
    return raw


def tax_tokens(value, ours=''):
    """Normalized tax ids found inside this text. Order kept, duplicates dropped.

    A value that is itself a tax id counts even when the separators are not
    the usual ones. So does a value that simply contains the company id.
    """
    found = []
    for match in _TOKEN.finditer(str(value or '')):
        token = _key(match.group(0))
        if _KEY.match(token) and token not in found:
            found.append(token)
    whole = _key(value)
    if _KEY.match(whole) and whole not in found:
        found.append(whole)
    needle = _key(ours)
    if len(needle) >= 8 and needle in whole and needle not in found:
        found.append(needle)
    return found


def tax_candidates(fields, ours=''):
    """``(path, text, token)`` for every tax id in the reading.

    A voice note is not printed on the paper, so ``nota`` is skipped.
    """
    found = []
    seen = set()

    def walk(value, path):
        if isinstance(value, dict):
            for key, item in value.items():
                name = str(key)
                if name == 'nota':
                    continue
                walk(item, name if not path else '%s.%s' % (path, name))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, '%s.%s' % (path or 'item', index))
        elif isinstance(value, str) and value.strip():
            name = (path or '').rsplit('.', 1)[-1].lower()
            if name == 'vat':
                named = _key(value)
                tokens = [named] if 8 <= len(named) <= 20 else []
                needle = _key(ours)
                if len(needle) >= 8 and needle in named and needle not in tokens:
                    tokens.append(needle)
            else:
                tokens = tax_tokens(value, ours)
            for token in tokens:
                slot = (path or 'value', token)
                if slot in seen:
                    continue
                seen.add(slot)
                found.append((path or 'value', value.strip(), token))

    if isinstance(fields, dict):
        walk(fields, '')
    return found


def seller_candidates(fields, ours=''):
    """Tax ids on the paper that are not the company's."""
    needle = _key(ours)
    return [row for row in tax_candidates(fields, ours) if row[2] != needle]


def without_company_tax_id(fields, ours):
    """A copy of the reading for the phone.

    A value that is this company's tax id is lifted out, whatever key the
    paper gave it. The establishment's own ids stay where they were.
    The second value is the company id only when the paper prints it.
    """
    import copy

    shown = copy.deepcopy(fields) if isinstance(fields, dict) else {}
    token = _key(ours)
    if not token:
        return shown, ''
    printed = [
        (path, text) for path, text, got in tax_candidates(shown, token)
        if got == token
    ]
    if not printed:
        return shown, ''
    paths = [path for path, text in printed if _key(text) == token]
    for path in paths:
        parts = [part for part in (path or '').split('.') if part]
        parent = shown
        for part in parts[:-1]:
            child = parent.get(part) if isinstance(parent, dict) else None
            if not isinstance(child, dict):
                parent = None
                break
            parent = child
        if isinstance(parent, dict) and parts and _key(parent.get(parts[-1])) == token:
            parent.pop(parts[-1], None)
    return shown, token


def reading_for_phone(fields, ours, seller=''):
    """What the phone shows.

    This company's id is lifted out under ``company_vat``. The
    establishment's id, when the same rule as the billable found one,
    is lifted out under ``issuer_vat``. Neither stays under the key the
    paper happened to use.
    """
    shown, company = without_company_tax_id(fields, ours)
    seller_token = _key(seller)
    if seller_token and seller_token != company:
        shown, _gone = without_company_tax_id(shown, seller_token)
        shown['issuer_vat'] = seller_token
    if company:
        shown['company_vat'] = company
    return shown
