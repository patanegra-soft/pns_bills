# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""A pair linked across piles: the phone sees it and offers no second slip."""
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
if not (_ROOT.parent / 'pns_secretary').is_dir():
    pytest.skip('pns_secretary is not next to this module', allow_module_level=True)
_TICKET = (
    _ROOT / 'common' / 'models' / 'bill_ticket.py'
).read_text(encoding='utf-8')
_JS = (
    _ROOT.parent / 'pns_secretary' / 'common' / 'static' / 'src' / 'app' / 'js' / 'app.js'
).read_text(encoding='utf-8')


def _body(name):
    return _TICKET.split('def %s(' % name)[1].split('\n    def ')[0]


def test_phone_row_names_the_pair_in_another_pile():
    away = _body('_pair_away')
    assert 'other.batch_id != line.batch_id' in away
    assert "('batch_id', '!=', line.batch_id.id)" in away
    assert "'link_away': self._pair_away(line)" in _body('_capture_row')
    assert "'drag': line.kind == 'pago'" in _body('_capture_row')


def test_dragging_a_slip_frees_the_one_from_another_pile():
    link = _body('_link_pay')
    assert "('pay_for_id', '=', ticket.id)" in link
    assert 'batch.line_ids.filtered' not in link


def test_a_drop_refuses_a_different_total():
    link = _body('_link_pay')
    assert 'same_total(' in link
    assert 'pay._reading()' in link
    err = _body('_link_error')
    assert "return 'amount'" in err
    assert 'same_total(' in err
    assert 'self._link_error(' in _body('_capture_link')
    js = _JS.split('async function linkRows')[1].split('function runMarked')[0]
    assert "data.error === 'amount'" in js
    assert "cardSays(li, 'link.amount')" in js
    assert 'The amounts do not match.' not in _JS
    assert "'amount': _('The amounts do not match.')" in _body('_capture_card')


def test_a_slip_moves_onto_the_ticket_pile():
    link = _body('_link_pay')
    assert 'self._ticket_line(batch, ticket_id)' in link
    assert 'pay.batch_id != home' in link
    assert "write({'batch_id': home.id})" in link
    assert 'pay._billed() or ticket._billed()' in link
    js = _JS.split('async function linkRows')[1].split('function runMarked')[0]
    assert 'data.dest' in js
    assert 'removeChild(tr)' in js


def test_phone_does_not_offer_a_second_slip():
    assert 'function offerSlipPairs' not in _JS
    assert 'function samePay' not in _JS
    offer = _body('_offer_pairs')
    assert 'self._pair_away(line)' in offer
    assert 'chosen_links(' in offer
    assert 'capture_ll' in offer
    paint = _JS.split('function paintBatchLine')[1].split('const changed')[0]
    assert "'↔ ' + line.link_away" not in paint
    assert 'line.link_away ||' in paint
    assert 'function rowTied' not in _JS
    assert 'dataset.odooLock' not in _JS
    assert "'pago'" not in _JS
    sig = _JS.split('function pileSig')[1].split('function paintOdooMark')[0]
    assert "link: tr.dataset.linkTo || ''" in sig
