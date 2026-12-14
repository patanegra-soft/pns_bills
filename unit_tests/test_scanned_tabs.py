# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""The facturable shows each reading as the phone shares it: Ticket and Slip tabs."""
import ast
import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TICKET = (
    _ROOT / 'common' / 'models' / 'bill_ticket.py'
).read_text(encoding='utf-8')
_VIEW = (
    _ROOT / 'common' / 'views' / 'bill_ticket_views.xml'
).read_text(encoding='utf-8')


def _reading_text():
    tree = ast.parse(_TICKET)
    node = next(
        n for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == '_reading_text'
    )
    scope = {'json': json}
    exec(compile(ast.Module([node], []), 'secretary_ticket', 'exec'), scope)
    return scope['_reading_text']


def test_reading_keeps_kind_first_and_every_fact():
    text = _reading_text()('pago', {'banco': 'Banco Ejemplo', 'aut': '123'})
    assert json.loads(text) == {'kind': 'pago', 'banco': 'Banco Ejemplo', 'aut': '123'}
    assert text.splitlines()[1].strip().startswith('"kind"')
    assert 'Banco Ejemplo' in text


def test_nothing_read_means_no_text():
    assert _reading_text()('ticket', {}) is False


def test_form_has_ticket_and_slip_tabs():
    assert '<page string="Ticket" name="scan_reading">' in _VIEW
    slip = _VIEW.split('name="slip_reading"')[1].split('</page>')[0]
    assert "('slip_reading', '=', False)" in slip
    compute = _TICKET.split('def _compute_scan_reading')[1].split('\n    @api')[0]
    assert "('pay_for_id', '=', expense.id)" in compute
    assert 'image' not in compute


def test_spanish_tab_names():
    for po in (
        _ROOT / 'stacks' / 'owl1' / 'pns_bills' / 'i18n' / 'es.po',
        _ROOT / 'stacks' / 'owl2' / 'pns_bills' / 'i18n' / 'es.po',
    ):
        text = po.read_text(encoding='utf-8')
        assert 'msgid "Slip"\nmsgstr "Justificante"' in text
        assert 'msgid "Ticket"\nmsgstr "Ticket"' in text
