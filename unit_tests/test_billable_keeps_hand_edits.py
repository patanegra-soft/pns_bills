# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""What someone corrects on a billable in Odoo stays when the paper speaks again."""
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TICKET = (_ROOT / 'common' / 'models' / 'bill_ticket.py').read_text(encoding='utf-8')


def _body(name):
    return _TICKET.split('def %s(' % name, 1)[1].split('\n    def ', 1)[0]


def test_a_hand_edit_of_a_paper_field_is_marked():
    write = _body('write')
    assert 'set(vals) & set(_PAPER)' in write
    assert "'corrected'" in write


def test_the_paper_skips_what_was_corrected_without_a_context_key():
    paper = _body('_paper_write')
    assert 'if key not in hand' in paper
    assert "rec.write({'corrected': had})" in paper
    assert 'context' not in paper and 'context' not in _body('write')


def test_every_paper_write_on_an_existing_billable_goes_through_it():
    one = _body('_take_one')
    assert 'rec.write(vals)' not in one and 'found.write(vals)' not in one
    assert one.count('._paper_write(') == 3
    assert 'self._paper_write(vals)' in _body('_write_sheet')
