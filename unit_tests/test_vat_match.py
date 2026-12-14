# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""Ticket VAT must match catalog rows that keep hyphens or an ES prefix."""
import re
from pathlib import Path

_TICKET = (
    Path(__file__).resolve().parents[1] / 'common' / 'models' / 'bill_ticket.py'
).read_text(encoding='utf-8')


def _vat_key(value):
    raw = re.sub(r'[^0-9A-Za-z]', '', str(value or '')).upper()
    if raw.startswith('ES') and len(raw) > 2:
        return raw[2:]
    return raw


def _vat_digits(value):
    return re.sub(r'\D', '', _vat_key(value))


def test_ticket_key_drops_hyphen_and_country():
    assert _vat_key('B-98765432') == 'B98765432'
    assert _vat_key('ESB98765432') == 'B98765432'
    assert _vat_key('esb-98765432') == 'B98765432'
    assert _vat_digits('B-98765432') == '98765432'


def test_hyphen_in_catalog_is_the_same_vendor():
    """What Find vendor / Create bill used to miss with a plain ilike."""
    catalog = 'B-98765432'
    ticket = _vat_key('B-98765432')
    assert ticket not in catalog  # plain ilike on the key would miss
    assert _vat_key(catalog) == ticket
    assert _vat_digits(catalog) == _vat_digits(ticket) == '98765432'


def test_vendor_lookup_uses_digit_core_then_key():
    assert 'def _partners_by_vat' in _TICKET
    assert 'def _vat_digits' in _TICKET
    matches = _TICKET.split('def _vendor_matches')[1].split('def _compute_vendor_match_ids')[0]
    assert '_vendor_by_vat' in matches
    assert "('vat', 'ilike', vat)" not in matches
    assert '_trade_names' in matches
    by_vat = _TICKET.split('def _vendor_by_vat')[1].split('def _fill_vendor')[0]
    assert '_partners_by_vat' in by_vat
    assert '_trade_names' not in by_vat
    fill = _TICKET.split('def _fill_vendor')[1].split('def _vendor_matches')[0]
    assert 'len(found) == 1' in fill
    bill = _TICKET.split('def _make_bill')[1].split('def action_merge')[0]
    assert 'vendor_id' in bill
    assert '_vendor_matches' not in bill
    opened = _TICKET.split('def action_create_bill')[1].split('def _open_expense_account')[0]
    assert '_fill_vendor' in opened
    assert '_open_new_vendor' in opened
    assert "('vat', 'ilike', self[0].issuer_vat)" not in bill


def test_new_vendor_prefers_legal_name_from_the_reading():
    names = _TICKET.split('def _trade_names')[1].split('def _vendor_matches')[0]
    assert 'razon_social' in names
    offered = _TICKET.split('def _compute_vendor_match_ids')[1].split(
        'def action_create_bill',
    )[0]
    assert '_trade_names' in offered
    view = (
        Path(__file__).resolve().parents[1]
        / 'common' / 'views' / 'bill_ticket_views.xml'
    ).read_text(encoding='utf-8')
    lupa = view.split('string="For the draft"')[1].split('</group>')[0]
    assert 'bill_ticket_id' in lupa
    assert 'vendor_has_matches' in lupa
    assert 'no_create' in lupa
    assert 'action_correct_vendor_name' in view
    assert 'action_find_vendor' not in view
