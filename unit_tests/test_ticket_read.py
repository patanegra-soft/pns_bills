# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""A card slip is still a ticket when its JSON is not one line."""
import sys
from pathlib import Path

import pytest

if not (Path(__file__).resolve().parents[2] / 'pns_secretary').is_dir():
    pytest.skip('pns_secretary is not next to this module', allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'common'))

from utils import ticket_read  # noqa: E402


def test_two_sheets_are_two_readings():
    """A slip beside the seller's paper is not folded into that paper."""
    text = '\n'.join([
        'comida',
        '{"emisor": "Bar", "total": 16, "fecha": "16/10/2026"}',
        'pago',
        '{"banco": "Banco Ejemplo", "tarjeta": "Visa 1234", "total": 16}',
    ])
    readings = ticket_read.peel_ticket_readings(text)
    assert [kind for kind, _fields in readings] == ['comida', 'pago']
    assert readings[0][1]['emisor'] == 'Bar'
    assert 'banco' not in readings[0][1]
    assert readings[1][1]['banco'] == 'Banco Ejemplo'
    assert readings[1][1]['tarjeta'] == 'Visa 1234'
    kind, fields, _rest = ticket_read.peel_ticket_payload(text)
    assert kind == 'comida'
    assert 'banco' not in fields


def test_a_second_sheet_cut_off_is_unfinished():
    """The first object closed. The sheet after it did not."""
    whole = '\n'.join([
        'comida',
        '{"total": 16}',
        'pago',
        '{"banco": "Banco Ejemplo", "total": 50}',
    ])
    assert not ticket_read.unfinished_object(whole)
    assert ticket_read.unfinished_object('\n'.join([
        'comida',
        '{"total": 16}',
        'pago',
        '{"banco": "Banco Ejemplo", "tarjeta":',
    ]))
    assert ticket_read.unfinished_object('comida\n{"total": 16}\npago\n')


def test_a_second_sheet_is_its_own_row():
    """The pile keeps one row per sheet of the same photo."""
    batch = (
        Path(__file__).resolve().parents[2] / 'pns_secretary'
        / 'common' / 'models' / 'secretary_scan_batch.py'
    ).read_text(encoding='utf-8')
    save = batch.split('def _save_read')[1].split('def _line_of')[0]
    assert '_store_sheets' in save
    assert 'born_from_id' in save
    ticket = (
        Path(__file__).resolve().parents[1]
        / 'common' / 'models' / 'bill_ticket.py'
    ).read_text(encoding='utf-8')
    assert 'peel_ticket_readings' in ticket.split('def _capture_save(')[1].split('\n    def ')[0]
    assert 'unfinished_object' in ticket.split('def _capture_unfinished(')[1].split('\n    def ')[0]
    make = batch.split('def _make_sheet')[1].split('def _copy_pin')[0]
    assert "'born_from_id': source.id" in make
    assert "'image': source.image" in make
    assert 'source.note' in make
    assert 'attempt' not in make
    pin = batch.split('def _copy_pin')[1].split('def _line_of')[0]
    assert 'capture_ll()' in pin
    assert 'pin_place(' in pin
    reread = batch.split('def reread_line')[1].split('def cancel_line')[0]
    assert 'born_from_id' in reread
    shot = batch.split('def replace_shot')[1].split('def _queue_line')[0]
    assert "'born_from_id': False" in shot


def test_a_one_line_ticket_stays_a_ticket():
    kind, fields, rest = ticket_read.peel_ticket_payload(
        'comida\n{"fecha": "2026-10-01", "total": 12.5, "emisor": "Bar"}\n',
    )
    assert kind == 'comida'
    assert fields['total'] == 12.5
    assert fields['emisor'] == 'Bar'
    assert rest == ''


def test_a_card_slip_broken_across_lines_keeps_its_facts():
    text = '\n'.join([
        'pago',
        '{',
        '  "fecha": "2026-10-01",',
        '  "hora": "10:22",',
        '  "total": 23.5,',
        '  "banco": "BANCO EJEMPLO",',
        '  "tarjeta": "1234",',
        '  "comercio": "E.S. ACME",',
        '  "tvp": "001"',
        '}',
    ])
    kind, fields, rest = ticket_read.peel_ticket_payload(text)
    assert kind == 'pago'
    assert fields['tarjeta'] == '1234'
    assert fields['banco'] == 'BANCO EJEMPLO'
    assert fields['total'] == 23.5
    assert rest == ''


def test_a_fenced_slip_is_still_pago():
    text = '\n'.join([
        '```json',
        '{"tarjeta": "0000", "total": 4.5, "comercio": "CAFÉ"}',
        '```',
    ])
    kind, fields, _rest = ticket_read.peel_ticket_payload(text)
    assert kind == 'pago'
    assert fields['tarjeta'] == '0000'
    assert fields['comercio'] == 'CAFÉ'


def test_pago_with_extra_words_on_the_first_line():
    kind, fields, _rest = ticket_read.peel_ticket_payload(
        'pago con tarjeta\n{"total": 8, "sn": "ABC"}',
    )
    assert kind == 'pago'
    assert fields['sn'] == 'ABC'


def test_a_cut_off_ticket_keeps_the_facts_that_closed():
    """Thinking ate the budget. What already closed is still printed."""
    kind, fields, _rest = ticket_read.peel_ticket_payload(
        'comida\n{"fecha": "2026-10-01", "emisor": "Bar", "total": 12.5, '
        '"lineas": [{"texto": "menu", "importe": 12.5}, {"texto": "ca',
    )
    assert kind == 'comida'
    assert fields['fecha'] == '2026-10-01'
    assert fields['emisor'] == 'Bar'
    assert fields['total'] == 12.5
    assert fields['lineas'] == [{'texto': 'menu', 'importe': 12.5}]
    assert ticket_read.unfinished_object(
        'comida\n{"fecha": "2026-10-01", "emisor":',
    )
    assert not ticket_read.unfinished_object(
        'comida\n{"fecha": "2026-10-01"}',
    )
    half = ticket_read.peel_ticket_payload(
        'pago\n{"total": 23.5, "comercio": "E.S. ACME", "tarjeta":',
    )
    assert half[0] == 'pago'
    assert half[1]['total'] == 23.5
    assert half[1]['comercio'] == 'E.S. ACME'
    assert 'tarjeta' not in half[1]


def test_a_slip_kind_line_does_not_throw_the_bank_and_the_card_away():
    """The model used to dump banco and tarjeta next to the word pago."""
    kind, fields, _rest = ticket_read.peel_ticket_payload(
        'pago banco: Banco De Ejemplo tarjeta: MC ************1234 '
        'comercio: *****1234 tvp: 01\n'
        '{"fecha": "03/10/2026", "hora": "09:36", "total": 9.75}',
    )
    assert kind == 'pago'
    assert fields['banco'] == 'Banco De Ejemplo'
    assert fields['tarjeta'] == 'MC ************1234'
    assert fields['tvp'] == '01'
    assert fields['total'] == 9.75


def test_a_printed_means_is_not_a_debit_or_credit_slot():
    """Old key debito_credito becomes medio. What the slip said stays."""
    kind, fields, _rest = ticket_read.peel_ticket_payload(
        'pago\n{"total": 9.75, "debito_credito": "DEBIT MASTERCARD"}',
    )
    assert kind == 'pago'
    assert fields['medio'] == 'DEBIT MASTERCARD'
    assert 'debito_credito' not in fields
    kind, fields, _rest = ticket_read.peel_ticket_payload(
        'pago\n{"total": 1, "medio": "PIX"}',
    )
    assert fields['medio'] == 'PIX'


def test_a_missing_total_is_the_base_plus_the_tax():
    base, iva, total = ticket_read.ticket_amounts(63.64, 6.36, None)
    assert round(total, 2) == 70.0
    assert base == 63.64
    _base, _iva, kept = ticket_read.ticket_amounts(63.64, 6.36, 70)
    assert kept == 70
    _base, _iva, zero = ticket_read.ticket_amounts(10, 1, 0)
    assert zero == 0
    base, _iva, total = ticket_read.ticket_amounts(0, 0, 9)
    assert base == 9 and total == 9


def test_nine_point_nine_nine_is_the_ten_percent_tax():
    assert ticket_read.closest_percent(9.9937, [0, 4, 10, 21]) == 10
    assert ticket_read.closest_percent(7.5, [0, 4, 10, 21]) is None


def test_a_posted_bill_shrinks_the_camera_photo():
    move = (
        Path(__file__).resolve().parents[1]
        / 'common' / 'models' / 'account_move.py'
    ).read_text(encoding='utf-8')
    assert 'def action_post' in move
    assert '_shrink_ticket_photos' in move
    ticket = (
        Path(__file__).resolve().parents[1]
        / 'common' / 'models' / 'bill_ticket.py'
    ).read_text(encoding='utf-8')
    assert 'def _shrink_billed_photos' in ticket
    assert 'pay_for_id' in ticket.split('def _shrink_billed_photos')[1].split('def _shrink_binary_image')[0]


def test_billables_have_no_json_export():
    body = (
        Path(__file__).resolve().parents[1]
        / 'common' / 'models' / 'bill_ticket.py'
    ).read_text(encoding='utf-8')
    assert 'def action_export' not in body
    assert 'def _export_row' not in body
    assert 'bill.ticket.import' not in body


def test_the_same_paper_on_another_card_does_not_fail_the_send():
    body = (
        Path(__file__).resolve().parents[1]
        / 'common' / 'models' / 'bill_ticket.py'
    ).read_text(encoding='utf-8').split('def _take_one')[1].split('def _stamp_pay')[0]
    assert "self.search([('fingerprint', '=', fp)], limit=1)" in body
    assert 'return same.id, False' in body


def test_take_tickets_names_the_caller_before_sudo():
    body = (
        Path(__file__).resolve().parents[1]
        / 'common' / 'models' / 'bill_ticket.py'
    ).read_text(encoding='utf-8')
    door = body.split('def _take_tickets')[1].split('def _drop_absent')[0]
    assert door.index('require_same_user') < door.index('_drop_absent')
    one = body.split('def _take_one')[1].split('def _stamp_pay')[0]
    assert 'rec.sender_id.id != user.id' in one
    assert 'expense.batch_id.user_id.id != user.id' in one
    assert one.index('rec.sender_id.id != user.id') < one.index('rec._paper_write(vals)')


def test_a_bill_blocks_the_phone_and_a_resend_does_not_rewrite_it():
    body = (
        Path(__file__).resolve().parents[1]
        / 'common' / 'models' / 'bill_ticket.py'
    ).read_text(encoding='utf-8').split('def _take_one')[1].split('def _stamp_pay')[0]
    assert "held._account_state() != 'open'" in body
    assert "rec._account_state() != 'open'" in body
    assert "found._account_state() != 'open'" in body
    assert "('sender_id', '=', user.id)" in body
    assert 'odoo_changed' not in body
    assert body.index("_account_state() != 'open'") < body.index('rec._paper_write(vals)')
    js = (
        Path(__file__).resolve().parents[2] / 'pns_secretary'
        / 'common' / 'static' / 'src' / 'app' / 'js' / 'app.js'
    ).read_text(encoding='utf-8')
    locked = js.split('function rowLocked')[1].split('function ')[0]
    assert 'return rowBilled(tr);' in locked
    billed = js.split('function rowBilled')[1].split('function ')[0]
    assert "account === 'draft'" in billed
    assert "account === 'posted'" in billed
    doc = (
        Path(__file__).resolve().parents[2] / 'pns_secretary' / 'docs' / 'fichas.md'
    ).read_text(encoding='utf-8')
    assert 'Con factura' in doc
    assert 'borrador o publicada' in doc


def test_a_ticket_photo_is_not_shrunk_down_to_a_blur():
    js = (
        Path(__file__).resolve().parents[2] / 'pns_secretary'
        / 'common' / 'static' / 'src' / 'app' / 'js' / 'app.js'
    ).read_text(encoding='utf-8')
    body = js.split('function shrinkPhoto')[1].split('function showCachedCalendar')[0]
    assert 'const max = 4096' in body
    assert 'w <= max && h <= max' in body
    assert "toDataURL('image/jpeg', 0.92)" in body
    assert '1600' not in body
    assert '0.8' not in body

