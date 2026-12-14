# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""Marked tickets get a new payer. Who scanned them stays."""
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TICKET = (
    _ROOT / 'common' / 'models' / 'bill_ticket.py'
).read_text(encoding='utf-8')
_VIEWS = (
    _ROOT / 'common' / 'views' / 'bill_ticket_views.xml'
).read_text(encoding='utf-8')


def test_the_list_action_opens_a_wizard_for_the_marked_rows():
    opened = _TICKET.split('def action_set_spender')[1].split(
        'class BillTicketImport',
    )[0]
    assert 'Select at least one ticket.' in opened
    assert "'bill.ticket.spender'" in opened
    assert 'self.ids' in opened
    server = _VIEWS.split('action_server_set_spender')[1].split(
        'action_server_merge',
    )[0]
    assert 'binding_model_id" ref="model_bill_ticket"' in server
    assert 'records.action_set_spender()' in server
    for catalog in ('stacks/owl1/pns_bills/i18n/es.po',
                    'stacks/owl2/pns_bills/i18n/es.po'):
        po = (_ROOT / catalog).read_text(encoding='utf-8')
        block = po.split('msgid "Set who paid"')[0].split('#. module:')[-1]
        assert 'action_server_set_spender' in block


def test_confirm_writes_the_payer_and_leaves_the_scanner():
    wizard = _TICKET.split('class BillTicketSpender')[1].split(
        'class BillTicketBill',
    )[0]
    field = wizard.split('spender_id = fields.Many2one(')[1].split(')')[0]
    assert 'required' not in field
    confirm = wizard.split('def action_confirm')[1]
    assert "write({'spender_id': spender.id})" in confirm
    assert 'sender_id' not in confirm
    assert 'spender.share' in confirm
    assert 'Choose who paid.' in confirm
    form = _VIEWS.split('view_bill_ticket_spender')[1].split(
        'action_bill_ticket',
    )[0]
    assert "domain=\"[('share', '=', False)]\"" in form
    assert 'name="spender_id" required="1"' in form
