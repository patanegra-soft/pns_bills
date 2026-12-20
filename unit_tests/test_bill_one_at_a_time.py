# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""Billable tickets: one Create bill gesture per row, not a mixed selection."""
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_TICKET = (
    _ROOT / 'common' / 'models' / 'bill_ticket.py'
).read_text(encoding='utf-8')
_VIEWS = (
    _ROOT / 'common' / 'views' / 'bill_ticket_views.xml'
).read_text(encoding='utf-8')
_OWL1_ASSETS = (
    _ROOT / 'stacks' / 'owl1' / 'pns_bills' / 'views' / 'assets.xml'
).read_text(encoding='utf-8')
_OWL2_MANIFEST = (
    _ROOT / 'stacks' / 'owl2' / 'pns_bills' / '__manifest__.py'
).read_text(encoding='utf-8')


def test_secretary_queues_the_reread_and_leaves_the_links_here():
    queued = _ROOT.parent / 'pns_secretary' / 'common' / 'models' / 'secretary_scan_batch.py'
    if not queued.exists():
        pytest.skip('pns_secretary is not next to this module')
    queued = queued.read_text(encoding='utf-8')
    reread = queued.split('def reread_line')[1].split('def cancel_line')[0]
    assert '_queue_line(line, reread=True)' in reread
    assert 'drop_pay_links' not in queued


def test_create_bill_takes_exactly_one_ticket():
    create = _TICKET.split('def action_create_bill')[1].split('def _make_bill')[0]
    assert 'len(self) != 1' in create
    assert 'Bill one ticket at a time.' in create
    assert 'Select at least one ticket.' not in create
    made = _TICKET.split('def _make_bill')[1].split('def action_merge')[0]
    assert '_bill_ref()' in made
    assert '_bill_day()' in made
    assert "'invoice_date': day or False" in made
    assert "'date': day or fields.Date.context_today(self)" in made
    day = _TICKET.split('def _bill_day')[1].split('def _bill_ref')[0]
    assert 'printed_day(self.ticket_date, months)' in day
    tax = _TICKET.split('def _purchase_tax')[1].split('def _line_command')[0]
    assert 'closest_percent(' in tax
    assert "('amount', '=', rate)" not in tax
    ref = _TICKET.split('def _bill_ref')[1].split('def _make_bill')[0]
    assert ref.index('self.ticket_number') < ref.index('scan_no')
    assert "kind or self[0].issuer_vat" not in ref
    vals = _TICKET.split('def _document_vals')[1].split('\n    def ')[0]
    assert "fields_.get('numero')" in vals
    again = _TICKET.split('def action_reread')[1].split('def action_create_bill')[0]
    assert 'bill.ticket.reread' in again
    assert "filtered('is_billed')" in again
    photo = _TICKET.split('def _reread_photo')[1].split('def _commit_reread')[0]
    assert '_commit_reread(' in photo
    assert 'read_image(' in photo
    assert 'peel_ticket_payload' not in photo
    assert '_read_photo_sheets' not in photo
    assert 'kind == current' not in photo
    saved = _TICKET.split('def _commit_reread')[1].split('def _facturables_from_read')[0]
    assert '_save_read(' in saved
    assert '_queue_line(root, reread=True)' in saved
    assert "pgcode', None) != '40001'" in saved
    assert 'fecha_factura' not in _TICKET
    assert 'button name="action_reread"' not in _VIEWS
    reread_act = _VIEWS.split('id="action_server_reread"')[1].split('</record>')[0]
    assert '<field name="binding_view_types">list,form</field>' in reread_act
    assert '_facturables_from_read(' in saved
    assert '_offer_pairs()' not in photo
    assert '_offer_pairs()' not in saved
    requeue = _TICKET.split('def _capture_requeue')[1].split('\n    def ')[0]
    assert 'self._drop_pay_links(line)' in requeue
    dropped_links = _TICKET.split('def _drop_pay_links')[1].split('\n    def ')[0]
    assert "'pay_held': True" in dropped_links
    assert "'pay_held': False" not in dropped_links
    assert "self.kind !=" not in photo
    scan = _TICKET.split('def _scan_line')[1].split('def _publish')[0]
    assert 'Line.sudo().browse(self.source_line_id)' in scan
    published = _TICKET.split('def _publish')[1].split('def _attach_slip')[0]
    assert 'rec._scan_line()' in published
    assert '.sudo()' not in published
    reread = _VIEWS.split('id="view_bill_ticket_reread_form"')[1].split('</record>')[0]
    assert 'widget="secretary_pdf_progress"' in reread
    assert 'result_html' in reread
    assert "attrs=\"{'invisible': [('state', '=', 'done')]}\"" in reread
    step = _TICKET.split('class BillTicketReread')[1].split('def _step')[1].split(
        'def action_start',
    )[0]
    assert 'Re-read %s.' in step
    assert 'Not read: %s.' in step
    assert '%s %s is now %s.' in step
    assert 'action_server_reread' in _VIEWS


def test_new_vendor_takes_the_address_printed_on_the_ticket():
    wizard = _TICKET.split('class BillTicketVendor(')[1].split(
        'class BillTicketBill(',
    )[0]
    for key in ('direccion', 'cp', 'ciudad', 'provincia', 'telefono', 'email'):
        assert "printed('%s')" % key in wizard
    assert "('street', 'zip', 'city', 'phone', 'email')" in wizard


def test_bill_wizard_opens_with_no_recent_account():
    """Created before the choice: a NOT NULL column refused it on a fresh user."""
    wizard = _TICKET.split('class BillTicketBill(')[1].split(
        'class BillTicketBillRecent',
    )[0]
    field = wizard.split('account_id = fields.Many2one(')[1].split(')')[0]
    assert 'required' not in field
    assert "raise UserError(_('Choose an expense account.'))" in wizard
    # Use on a Recent row saves the wizard first; a required empty field
    # stopped it. Create bill is the one that asks.
    form = _VIEWS.split('view_bill_ticket_bill"')[1].split('</group>')[0]
    assert '<field name="account_id"' in form
    assert 'required="1"' not in form


def test_row_and_form_have_create_bill_list_action_does_not():
    tree = _VIEWS.split('view_bill_ticket_tree')[1].split(
        'view_bill_ticket_form',
    )[0]
    assert 'name="action_create_bill"' in tree
    form = _VIEWS.split('view_bill_ticket_form')[1].split(
        'view_bill_ticket_search',
    )[0]
    assert 'name="action_create_bill"' in form
    # One ticket at a time: no server action a list could bind.
    assert 'action = records.action_create_bill()' not in _VIEWS


def test_bill_wizard_puts_the_account_above_the_recent_list():
    """Invisible fields in the same group sat the picker beside four empty rows."""
    form = _VIEWS.split('view_bill_ticket_bill')[1].split(
        'view_bill_ticket_vendor',
    )[0]
    assert form.find('name="account_id"') < form.find('name="recent_pick"')
    account = form.split('<group>')[1].split('</group>')[0]
    recent = form.split('string="Recent"')[1].split('</group>')[0]
    assert 'name="account_id"' in account
    assert 'name="recent_pick"' not in account
    assert 'ticket_ids' not in account
    # One click on an option puts the account above. No row form, no buttons.
    assert '<field name="recent_pick" widget="radio"' in recent
    assert 'action_use' not in form and 'action_drop' not in form
    wizard = _TICKET.split('class BillTicketBill(')[1].split(
        'class BillTicketBillRecent',
    )[0]
    pick = wizard.split("@api.onchange('recent_pick')")[1].split('\n    @')[0]
    assert 'self.account_id = self.recent_pick.account_id' in pick
    assert "domain=\"[('bill_id', '=', bill_ref)]\"" in wizard
    assert '_hidden' not in _TICKET


def test_bill_recent_list_follows_the_chart_code_not_last_used():
    """The picker remembers last used. The list is what accountants scan: code."""
    listed = _TICKET.split('def _recent_accounts')[1].split(
        '\n    def _fill_recent',
    )[0]
    assert "sorted(key=lambda account: account.code or '')" in listed
    assert 'newest first' not in listed
    row = _TICKET.split("class BillTicketBillRecent")[1].split(
        '\nclass ',
    )[0]
    assert "_order = 'code, id'" in row
    assert "_rec_name = 'name'" in row
    assert 'related=' in row and 'account_id.code' in row


def test_recent_comes_from_the_account_left_on_the_bills():
    """A correction made on the bill is the account that counts."""
    wizard = _TICKET.split('class BillTicketBill(')[1].split(
        'class BillTicketBillRecent',
    )[0]
    used = wizard.split('def _used_lines')[1].split('\n    def ')[0]
    assert "('bill_from_ticket', '=', True)" in used
    assert "('company_id', '=', self.env.company.id)" in used
    assert 'create_uid' not in used
    assert 'invoice_line_ids' in used
    listed = wizard.split('def _recent_id_list')[1].split('\n    def ')[0]
    assert 'self._used_lines()' in listed
    assert 'allowed' in listed
    assert 'self._recent_limit()' in listed
    assert 'recent_expense_accounts.%s' not in wizard
    defaults = wizard.split('def default_get')[1].split('\n    def ')[0]
    assert "res['account_id']" not in defaults
    for stack in ('owl1', 'owl2', 'owl3'):
        po = (_ROOT / 'stacks' / stack / 'pns_bills' / 'i18n' / 'es.po').read_text(encoding='utf-8')
        assert 'field_bill_ticket_bill_recent__account_id' in po
    assert '_remember_account' not in _TICKET
    assert 'last_expense_account' not in _TICKET


def test_billable_list_filters_billed_and_orders_unbilled_first():
    """No filter is everyone. Unbilled sit first, then arrival at billables."""
    search = _VIEWS.split('view_bill_ticket_search')[1].split(
        'view_bill_ticket_bill',
    )[0]
    assert 'name="filter_not_billed"' in search
    assert 'string="Not billed"' in search
    assert "('is_billed', '=', False)" in search
    assert 'name="filter_billed"' in search
    assert 'string="Billed"' in search
    assert "('is_billed', '=', True)" in search
    assert 'search_default_filter_not_billed' not in _VIEWS
    assert 'search_default_filter_billed' not in _VIEWS
    assert "_order = 'is_billed, sent_at desc, id desc'" in _TICKET
    assert 'store=True' in _TICKET.split('is_billed = fields.Boolean')[1].split(
        'fingerprint =',
    )[0]
    tree = _VIEWS.split('view_bill_ticket_tree')[1].split(
        'view_bill_ticket_form',
    )[0]
    assert 'default_order="is_billed, sent_at desc, id desc"' in tree


def test_no_multi_select_bill_js():
    assert 'secretary_ticket_tree_v14.js' not in _OWL1_ASSETS
    assert 'secretary_ticket_list.js' not in _OWL2_MANIFEST
    assert not (
        _ROOT / 'stacks' / 'owl1' / 'pns_bills' / 'static' / 'src' / 'js'
        / 'secretary_ticket_tree_v14.js'
    ).exists()
    assert not (
        _ROOT / 'stacks' / 'owl2' / 'pns_bills' / 'static' / 'src' / 'js'
        / 'secretary_ticket_list.js'
    ).exists()


def test_the_bill_column_opens_the_vendor_bill():
    """The list uses the shared row link. Secretary does not keep a copy."""
    tree = _VIEWS.split('view_bill_ticket_tree')[1].split(
        'view_bill_ticket_form',
    )[0]
    assert 'name="move_id" widget="pns_row_link"' in tree
    assert 'name="display_name" invisible="1"' in tree
    assert 'secretary_open_move' not in tree
    assert 'open_move' not in _OWL1_ASSETS
    assert 'open_move' not in _OWL2_MANIFEST
    assert not (
        _ROOT / 'stacks' / 'owl1' / 'pns_bills' / 'static' / 'src' / 'js'
        / 'open_move_v14.js'
    ).exists()
    assert not (
        _ROOT / 'stacks' / 'owl2' / 'pns_bills' / 'static' / 'src' / 'js'
        / 'open_move.js'
    ).exists()


def test_the_grid_calls_the_slip_a_receipt():
    tree = _VIEWS.split('view_bill_ticket_tree')[1].split(
        'view_bill_ticket_form',
    )[0]
    assert 'name="has_payment" string="Receipt"' in tree


def test_create_bill_waits_until_the_form_is_saved():
    form = _VIEWS.split('view_bill_ticket_form')[1].split(
        'view_bill_ticket_search',
    )[0]
    assert 'bill_create_bill' in form
    tree = _VIEWS.split('view_bill_ticket_tree')[1].split(
        'view_bill_ticket_form',
    )[0]
    assert 'bill_create_bill' not in tree
    css = (
        _ROOT / 'common' / 'static' / 'src' / 'css' / 'bill_ticket.css'
    ).read_text(encoding='utf-8')
    assert '.o_form_editable .bill_create_bill' in css


def test_kind_and_subkind_are_called_what_their_labels_say():
    """The AI reads the model by itself: a field's name and its label tell the same thing."""
    assert "kind = fields.Char(string='Kind')" in _TICKET
    assert "string='Subkind'" in _TICKET
    moved = _TICKET.split('def _auto_init')[1].split('\n    def ')[0]
    assert 'concept' not in _TICKET.replace(moved, '')
    assert 'concept' not in _VIEWS
    assert 'RENAME COLUMN concept TO kind' in moved
    assert moved.index('RENAME COLUMN') < moved.index('super()._auto_init()')
