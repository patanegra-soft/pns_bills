# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""Facturables: Link payments puts a loose slip on its ticket across piles."""
from pathlib import Path
import sys

import pytest

_ROOT = Path(__file__).resolve().parents[1]
if not (_ROOT.parent / 'pns_secretary').is_dir():
    pytest.skip('pns_secretary is not next to this module', allow_module_level=True)
sys.path.insert(0, str(_ROOT / 'common'))

from utils import pay_link  # noqa: E402

_TICKET = (
    _ROOT / 'common' / 'models' / 'bill_ticket.py'
).read_text(encoding='utf-8')
_VIEWS = (
    _ROOT / 'common' / 'views' / 'bill_ticket_views.xml'
).read_text(encoding='utf-8')


def _body():
    return _TICKET.split('def action_link_pays')[1].split('def action_unlink_pays')[0]


def test_same_rule_as_the_phone():
    rows = [
        {'id': 1, 'kind': 'pago', 'fields': {'total': '12,10', 'fecha': '06/10/2026', 'hora': '13:05', 'emisor': 'Bar'}},
        {'id': 10, 'kind': 'comida', 'fields': {'total': 12.1, 'fecha': '2026-10-06', 'hora': '13:18', 'emisor': 'Bar'}},
        {'id': 2, 'kind': 'pago', 'fields': {'total': 12.2, 'fecha': '2026-10-06', 'hora': '13:05', 'emisor': 'Bar'}},
        {'id': 11, 'kind': 'comida', 'fields': {'total': 12.2, 'fecha': '2026-10-06', 'hora': '13:05', 'emisor': 'Other'}},
    ]
    assert pay_link.chosen_links(rows, lambda *_args: False) == [(1, 10)]


def test_action_uses_the_selection_and_the_shared_rule():
    body = _body()
    assert "_account_state() != 'open'" in body
    assert 'spender_id' not in body
    assert 'chosen_links(' in body and '_places_match' in body
    assert 'line.fields_json' in body
    assert 'capture_ll' in body
    assert 'source_batch_id' in body
    assert 'There is no payment in the selection.' in body
    assert 'No payment match found.' in body
    assert 'A shared distinctive word is enough' in _TICKET
    assert "env['bill.ticket.link']" in body
    assert 'UserError' not in body
    assert 'not line.pay_for_id' in body
    assert 'not line.pay_held' not in body
    assert 'seated' in body
    assert '_linked_slip(line)' in body
    assert '_billable_of(pago)' in body
    assert "env['bill.ticket.link']" in body
    assert 'tag\': \'reload\'' not in body


def test_two_marked_rows_use_the_finger_rule():
    body = _body()
    assert '_pointed_pair()' in body
    assert 'chosen_links(' in body
    hand = _TICKET.split('def _pointed_pair')[1].split('def _drop_slip_facturable')[0]
    assert 'same_total(' in hand
    assert 'len(self) != 2' in hand
    assert 'No payment match found.' in hand
    assert 'chosen_links(' not in hand
    assert "'pay_for_id': owe_line.id" in hand
    assert "label == 'pago'" in hand
    assert 'if not line or not line.kind' not in hand
    assert '_give_pay(owe_rec, pay_rec)' in hand


def test_slip_line_points_at_the_ticket_and_its_row_goes():
    body = _body()
    assert "'pay_for_id': owe_line.id" in body
    assert '_apply_pay(owe_line, rec=owe_rec, pago=pay_line)' in body
    assert '_drop_slip_facturable(pay_line, owe_rec, pay_rec)' in body
    drop = _TICKET.split('def _drop_slip_facturable')[1].split('def action_unlink_pays')[0]
    assert 'gone.unlink()' in drop


def test_a_stale_phone_does_not_open_the_slip_again():
    take = _TICKET.split('def _take_one')[1].split('def _stamp_pay')[0]
    guard = take.split("ticket.get('hold')")[0]
    assert "== 'pago' and expense.pay_for_id" in guard


def test_list_action_and_spanish():
    assert 'action = records.action_link_pays()' in _VIEWS
    link = _VIEWS.split('view_bill_ticket_link_form')[1].split('</record>')[0]
    assert 'result_html' in link
    assert 'secretary_pdf_progress' not in link
    for po in (
        _ROOT / 'stacks' / 'owl1' / 'pns_bills' / 'i18n' / 'es.po',
        _ROOT / 'stacks' / 'owl2' / 'pns_bills' / 'i18n' / 'es.po',
    ):
        text = po.read_text(encoding='utf-8')
        assert 'msgid "Link payments"\nmsgstr "Vincular pagos"' in text
        assert 'msgid "Unlink payments"\nmsgstr "Desvincular pagos"' in text
        assert 'msgid "The amounts do not match."\nmsgstr "Los importes no coinciden."' in text
    assert '<delete model="ir.actions.server" id="action_server_export"/>' not in _VIEWS
    assert '<delete model="ir.actions.server" id="action_server_import"/>' not in _VIEWS
    # One block, in menu order: merge, who paid, read again, link, unlink.
    order = (
        ('action_server_merge', '20'),
        ('action_server_set_spender', '21'),
        ('action_server_reread', '22'),
        ('action_server_link_pays', '23'),
        ('action_server_unlink_pays', '24'),
    )
    for xmlid, seq in order:
        block = _VIEWS.split('id="%s"' % xmlid)[1].split('</record>')[0]
        assert ('<field name="sequence">%s</field>' % seq) in block
    # Odoo draws the Action menu. A line painted on top does not stay.
    css = (_ROOT / 'common' / 'static' / 'src' / 'css' / 'bill_ticket.css').read_text(encoding='utf-8')
    assert 'o_secretary_action_divider' not in css
    body = _TICKET.split('def action_unlink_pays')[1].split('def action_set_spender')[0]
    assert 'unlink_pay' in body
    assert '_take_one' in body
    assert 'pay.image' in body
    assert 'pay.fields_json' in body
    assert 'There is no linked payment in the selection.' in body
