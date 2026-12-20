# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""The photo reader is asked what the context says, not a text in the code."""
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
if not (_ROOT.parent / 'pns_secretary').is_dir():
    pytest.skip('pns_secretary is not next to this module', allow_module_level=True)
sys.path.insert(0, str(_ROOT / 'common'))

from utils.ticket_read import (  # noqa: E402
    SCAN_CONTEXT_CODE, TICKET_KINDS, scan_instruction,
)

_PACK = (
    _ROOT / 'common' / 'ai' / 'contexts' / 'domain' / SCAN_CONTEXT_CODE
    / ('%s.xml' % SCAN_CONTEXT_CODE)
).read_text(encoding='utf-8')
_CTRL = (_ROOT.parent / 'pns_secretary' / 'common' / 'controllers' / 'secretary.py').read_text(
    encoding='utf-8',
)
_TICKET = (_ROOT / 'common' / 'models' / 'bill_ticket.py').read_text(encoding='utf-8')
_READ = (_ROOT.parent / 'pns_secretary' / 'common' / 'utils' / 'image_read.py').read_text(encoding='utf-8')


def test_the_context_ships_and_stays_out_of_the_chat():
    assert '<code>%s</code>' % SCAN_CONTEXT_CODE in _PACK
    assert '<agent_codes>none</agent_codes>' in _PACK


def test_the_reader_knows_what_the_reading_is_for():
    assert 'vendor bill draft' in _PACK
    for key in ('destinatario', 'destinatario_nif', 'numero', 'nif'):
        assert '- %s' % key in _PACK
    assert 'Never infer, complete or guess' in _PACK
    assert 'Never take part of a longer code' in _PACK
    assert 'that number goes in numero' in _PACK
    assert 'that date goes in' in _PACK
    assert 'A two-digit year stays two digits' in _PACK
    assert 'Do not write a year that is not on the paper' in _PACK
    assert 'that amount goes in total' in _PACK
    assert 'does not replace fecha, numero or total' in _PACK
    assert 'Each whole sheet is its own reading' in _PACK
    assert 'is not a reading of its own' in _PACK
    assert 'printed on that strip stays out' in _PACK
    assert 'on that sheet' in _PACK
    assert 'Stop after the last object.' in _PACK
    assert 'Then one JSON object.' not in _PACK
    assert 'Stop after the JSON object.' not in _PACK


def test_the_kinds_come_from_the_code_catalog():
    text = scan_instruction(_PACK)
    assert text.startswith('# Reading a ticket photo')
    assert '<metadata>' not in text
    assert text.endswith('Kinds: %s.' % ', '.join(TICKET_KINDS))


def test_no_context_no_reading():
    assert scan_instruction('') == ''
    assert scan_instruction('<context><metadata/></context>') == ''
    read = _READ
    assert 'is not active' in read
    assert '_SCAN_PROMPT' not in _CTRL
    assert 'def _scan_message' not in _CTRL
    message = _TICKET.split('    def _capture_message(')[1].split('\n    def ')[0]
    assert "('code', '=', SCAN_CONTEXT_CODE), ('active', '=', True)" in message
    assert "scan_instruction(\n            ctx.content or ''," in message


def test_the_subkind_comes_from_the_paper_and_the_tickets():
    """No list of subkinds in the module: the reader names one, the tickets keep it."""
    assert '- subkind:' in _PACK
    assert 'write it exactly as listed' in _PACK
    assert 'never worked out from the time or the price' in _PACK
    text = scan_instruction(
        _PACK, {'combustible': ['diesel', 'petrol'], 'material': []}, 'English',
    )
    assert 'Kinds: %s.' % ', '.join(TICKET_KINDS) in text
    assert text.endswith(
        'Subkinds in use: combustible: diesel, petrol.\n\nSubkind language: English.'
    )
    assert 'material:' not in text


def test_without_subkinds_the_instruction_ends_on_the_kinds():
    assert scan_instruction(_PACK, {}, '').endswith('Kinds: %s.' % ', '.join(TICKET_KINDS))
