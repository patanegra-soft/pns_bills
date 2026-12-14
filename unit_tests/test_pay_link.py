# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""A slip matches one expense on the cents, the day and a near clock."""
from pathlib import Path
import sys

import pytest

if not (Path(__file__).resolve().parents[2] / 'pns_secretary').is_dir():
    pytest.skip('pns_secretary is not next to this module', allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'common'))

from utils import pay_link  # noqa: E402


def test_a_pointed_pair_only_needs_the_same_cents():
    pay = {'total': '12,10', 'fecha': '23/11/2026', 'emisor': 'BAR EJEMPLO'}
    bill = {'total': 12.1, 'fecha': '24.11.2026', 'emisor': 'HOTEL EJEMPLO'}
    assert pay_link.same_total(pay, bill) is True
    assert pay_link.same_total(pay, dict(bill, total='12,11')) is False
    assert pay_link.same_total(dict(pay, total=''), bill) is False
    assert pay_link.same_total(None, bill) is False


def test_cents_ignore_the_way_the_amount_was_written():
    assert pay_link.cents(12.1) == 1210
    assert pay_link.cents('12.10') == 1210
    assert pay_link.cents('12,10') == 1210
    assert pay_link.cents('1.234,50') == 123450
    assert pay_link.cents('12.105') == 1211
    assert pay_link.cents(12.1) != pay_link.cents(12.11)
    assert pay_link.cents('') is None
    assert pay_link.cents('no') is None


def _slip(**extra):
    row = {'kind': 'pago', 'total': 12.1, 'fecha': '2026-09-30', 'hora': '14:12', 'emisor': 'Bar'}
    row.update(extra)
    return row


def _bill(**extra):
    row = {'kind': 'comida', 'total': '12,10', 'fecha': '30/09/2026', 'hora': '14:05', 'emisor': 'Bar'}
    row.update(extra)
    return row


def test_a_different_amount_never_reaches_the_clock():
    assert pay_link.consider(_slip(total=2000), _bill(total='0,50', hora='14:12')) == 'no'


def test_two_coffees_are_not_a_pair():
    assert pay_link.consider(_slip(kind='comida'), _bill()) == 'no'
    assert pay_link.consider(_slip(), _bill(kind='pago')) == 'no'


def test_the_clear_case_links_without_asking():
    assert pay_link.consider(_slip(), _bill()) == 'yes'
    # Three hours either way by default: the bill is printed, then paid.
    assert pay_link.consider(_slip(hora='17:05'), _bill()) == 'yes'
    assert pay_link.consider(_slip(hora='11:05'), _bill()) == 'yes'
    assert pay_link.consider(_slip(hora='17:06'), _bill()) == 'no'
    # Settings may make it shorter.
    assert pay_link.consider(_slip(hora='14:21'), _bill(), minutes=15) == 'no'


def test_a_bill_printed_before_paying_links_on_the_pin():
    here = (40.4168000, -3.7038000)
    slip = _slip(
        total=26.8, fecha='08/12/2026', hora='13:34', emisor='', comercio='',
        lat=here[0], lng=here[1],
    )
    bill = _bill(
        total=26.8, fecha='08/12', hora='12:52', emisor='', nif='B12345674',
        scan_day='2026-12-08', lat=here[0], lng=here[1],
    )
    rows = [
        {'id': 1, 'kind': 'pago', 'fields': slip},
        {'id': 2, 'kind': 'comida', 'fields': bill},
    ]
    assert pay_link.chosen_links(rows, lambda *_a: False) == [(1, 2)]
    assert pay_link.chosen_links(rows, lambda *_a: False, minutes=15) == []


class _Params:
    def __init__(self, value):
        self.value = value

    def sudo(self):
        return self

    def get_param(self, _key):
        return self.value


def test_the_minutes_come_from_settings():
    assert pay_link.pay_minutes({'ir.config_parameter': _Params(None)}) == 180
    assert pay_link.pay_minutes({'ir.config_parameter': _Params('45')}) == 45
    assert pay_link.pay_minutes({'ir.config_parameter': _Params('0')}) == 180
    assert pay_link.pay_minutes({'ir.config_parameter': _Params('no')}) == 180


def test_the_same_tax_id_does_not_link_by_itself():
    assert pay_link.consider(
        _slip(total=9, fecha='2026-01-01'),
        _bill(total=8, fecha='2026-01-01', nif='B123', emisor='Bar'),
    ) == 'no'
    assert pay_link.consider(
        _slip(nif='B123'), _bill(nif='A999'),
    ) == 'no'


def test_a_reordered_name_without_a_tax_id_asks():
    assert pay_link.day('17/08/26') == '2026-08-17'
    slip = _slip(total=70, fecha='17/08/26', hora='14:07', emisor='HOTEL ACME')
    bill = _bill(kind='hotel', total=70, fecha='17/08/26', hora='', emisor='ACME HOTEL')
    assert pay_link.consider(slip, bill) == 'ask'
    assert pay_link.finish(slip, bill, True) == 'yes'
    assert pay_link.finish(slip, bill, False) == 'no'


def test_a_printed_shop_on_comercio_is_the_slip_name():
    """A masked comercio stays a code. A written one is the shop."""
    assert pay_link.place_name({
        'comercio': '*****1234',
    }) == ''
    assert pay_link.place_name({
        'comercio': 'E.S-PETRO EJEMPLO',
    }) == 'e.s-petro ejemplo'
    slip = _slip(
        total=50, fecha='14-10-26', hora='18:21',
        emisor='', comercio='E.S-PETRO EJEMPLO',
    )
    bill = _bill(
        total=50, fecha='14/10/2026', hora='',
        emisor='E.S. PETROEJEMPLO',
    )
    assert pay_link.consider(slip, bill) == 'ask'


def test_plaza_3_asks_about_cafeteria_plaza_tres():
    assert pay_link.place_name({
        'comercio': '*****1234', 'direccion': 'PLAZA 3',
    }) == 'plaza 3'
    assert pay_link.place_name({
        'emisor': 'CAFETERÍA PLAZA TRES',
        'direccion': 'Calle Mayor, 1',
    }) == 'cafetería plaza tres'
    slip = _slip(
        total=9.75, fecha='03/10/2026', hora='09:36',
        emisor='', comercio='*****1234', direccion='PLAZA 3',
    )
    bill = _bill(
        total=9.75, fecha='03/10/2026', hora='9:36',
        emisor='CAFETERÍA PLAZA TRES', nif='B98765432',
    )
    assert pay_link.consider(slip, bill) == 'ask'


def test_fifty_metres_links_when_the_name_does_not():
    here = (40.4168000, -3.7038000)
    slip = _slip(
        emisor='CERVECERIA EJEMPLO 1', total=2.3, fecha='09/10/2026', hora='09:19',
        lat=here[0], lng=here[1],
    )
    bill = _bill(
        emisor='G. E. J HOSTELERIA EJEMPLO S. L',
        total=2.3, fecha='09/10/2026', hora='9:19',
        lat=here[0] + (40.0 / 111320.0), lng=here[1],
    )
    rows = [
        {'id': 1, 'kind': 'pago', 'fields': slip},
        {'id': 2, 'kind': 'comida', 'fields': bill},
    ]
    assert pay_link.consider(slip, bill) == 'ask'
    assert pay_link.chosen_links(rows, lambda *_args: False) == [(1, 2)]
    far = dict(bill)
    far['lat'] = here[0] + (80.0 / 111320.0)
    assert pay_link.chosen_links(
        [{'id': 1, 'kind': 'pago', 'fields': slip},
         {'id': 2, 'kind': 'comida', 'fields': far}],
        lambda *_args: False,
    ) == []
    late = dict(slip)
    late['hora'] = '12:20'
    assert pay_link.chosen_links(
        [{'id': 1, 'kind': 'pago', 'fields': late},
         {'id': 2, 'kind': 'comida', 'fields': bill}],
        lambda *_args: False,
    ) == []
    bare = dict(bill)
    bare.pop('lat')
    bare.pop('lng')
    assert pay_link.chosen_links(
        [{'id': 1, 'kind': 'pago', 'fields': slip},
         {'id': 2, 'kind': 'comida', 'fields': bare}],
        lambda *_args: False,
    ) == []
    other_id = dict(slip)
    other_id['nif'] = 'B111'
    other_bill = dict(bill)
    other_bill['nif'] = 'B222'
    assert pay_link.consider(other_id, other_bill) == 'no'


def test_a_pre_printed_pad_date_is_a_day():
    """The pad prints ``__ de ____ de __``; the reader copies it as written."""
    assert pay_link.day('30 de 10 de 26') == '2026-10-30'
    assert pay_link.day('30 di 10 di 2026') == '2026-10-30'
    assert pay_link.day('2026-10-30T10:50:00') == '2026-10-30'
    assert pay_link.day('31/02/2026') == ''
    assert pay_link.day('10:50') == ''
    slip = _slip(
        total=12.8, fecha='30/10/2026', hora='10:50',
        emisor='BAR EL EJEMPLO',
    )
    bill = _bill(
        total='12,8', fecha='30 de 10 de 26', hora='',
        emisor='BAR EL EJEMPLO',
    )
    assert pay_link.consider(slip, bill) == 'yes'


def test_a_ticket_with_the_month_in_words_pairs_its_slip():
    """The slip prints ``4-11-26``; the ticket, ``4 de noviembre de 2026``."""
    import pytest
    pytest.importorskip('babel')
    from odoo.addons.pns_secretary.utils.capture_read import month_words

    slip = _slip(
        total=6.0, fecha='4-11-26', hora='9:13', emisor='BAR EL EJEMPLO',
        scan_day='2026-11-05',
    )
    bill = _bill(
        total='6,00', fecha='4 de noviembre de 2026', hora='',
        emisor='BAR EL EJEMPLO', scan_day='2026-11-05',
    )
    rows = [
        {'id': 1, 'kind': 'pago', 'fields': slip},
        {'id': 2, 'kind': 'comida', 'fields': bill},
    ]
    assert pay_link.chosen_links(rows, lambda *_a: False) == []
    months = month_words(('en_US', 'es_ES'))
    assert pay_link.chosen_links(rows, lambda *_a: False, months) == [(1, 2)]


def test_the_bank_on_the_issuer_line_is_not_the_shop():
    slip = _slip(
        emisor='BANCO EJEMPLO', banco='Banco  Ejemplo', direccion='',
        comercio='RESTAURANTE ACME',
    )
    assert pay_link.place_name(slip) == 'restaurante acme'
    asked = []

    def ask(pay, ticket):
        asked.append((pay_link.place_name(pay), pay_link.place_name(ticket)))
        return True

    rows = [
        {'id': 1, 'kind': 'pago', 'fields': slip},
        {'id': 2, 'kind': 'comida', 'fields': _bill(emisor='ACME')},
    ]
    assert pay_link.chosen_links(rows, ask) == [(1, 2)]
    assert asked == [('restaurante acme', 'acme')]
    only_bank = _slip(emisor='BANCO EJEMPLO', banco='BANCO EJEMPLO', comercio='')
    assert pay_link.place_name(only_bank) == ''


def test_an_unreadable_date_uses_the_day_of_the_photo():
    slip = _slip(
        total=12.8, fecha='30/10/2026', hora='10:50',
        emisor='BAR EL EJEMPLO', scan_day='2026-10-30',
    )
    bill = _bill(
        total='12,8', fecha='3? de 1? de 26', hora='',
        emisor='BAR EL EJEMPLO', scan_day='2026-10-30',
    )
    assert pay_link.consider(slip, bill) == 'yes'
    late = dict(bill, scan_day='2026-10-31')
    assert pay_link.consider(slip, late) == 'no'
    printed = dict(bill, fecha='29/10/2026')
    assert pay_link.consider(slip, printed) == 'no'


def test_a_slip_without_a_name_does_not_ask_and_needs_the_pins():
    asked = []

    def ask(*_args):
        asked.append(1)
        return True

    here = (40.4168000, -3.7038000)
    slip = _slip(
        total=12.8, fecha='30/10/2026', hora='10:50', emisor='',
        lat=here[0], lng=here[1],
    )
    bill = _bill(
        total='12,8', fecha='', hora='', emisor='BAR EL EJEMPLO',
        scan_day='2026-10-30',
    )
    rows = [
        {'id': 1, 'kind': 'pago', 'fields': slip},
        {'id': 2, 'kind': 'comida', 'fields': bill},
    ]
    assert pay_link.chosen_links(rows, ask) == []
    assert asked == []
    near = dict(bill, lat=here[0], lng=here[1])
    rows[1] = {'id': 2, 'kind': 'comida', 'fields': near}
    assert pay_link.chosen_links(rows, ask) == [(1, 2)]
    assert asked == []


def test_a_far_clock_stops_even_after_a_yes():
    slip = _slip(hora='18:00', emisor='HOTEL ACME')
    bill = _bill(hora='14:05', emisor='ACME HOTEL')
    assert pay_link.finish(slip, bill, True) == 'no'


def test_two_candidates_is_not_a_link():
    assert pay_link.unique_links([(1, 10), (2, 11)]) == [(1, 10), (2, 11)]
    assert pay_link.unique_links([(1, 10), (1, 11)]) == []
    assert pay_link.unique_links([(1, 10), (2, 10)]) == []


def test_a_slip_is_a_kind_and_not_an_expense():
    door = (
        Path(__file__).resolve().parents[2] / 'pns_secretary' / 'common' / 'controllers' / 'secretary.py'
    ).read_text(encoding='utf-8')
    pack = (
        Path(__file__).resolve().parents[1] / 'common' / 'ai' / 'contexts'
        / 'domain' / 'bill_ticket_reading' / 'bill_ticket_reading.xml'
    ).read_text(encoding='utf-8')
    kinds = (
        Path(__file__).resolve().parents[1] / 'common' / 'utils' / 'ticket_read.py'
    ).read_text(encoding='utf-8')
    assert "'pago'" in kinds.split('TICKET_KINDS')[1].split(')')[0]
    assert 'is pago' in pack
    assert 'medio (how it was paid' in pack
    assert 'debito_credito' not in pack
    assert 'tarjeta' in pack
    assert 'banco' in pack
    take = (
        Path(__file__).resolve().parents[1] / 'common' / 'models' / 'bill_ticket.py'
    ).read_text(encoding='utf-8')
    body = take.split('def _take_tickets')[1].split('def _ask_decision')[0]
    # Orphan pays are billables; _take_tickets no longer skips kind pago.
    assert "(raw.get('kind') or '') == 'pago'" not in body
    stamp = take.split('def _stamp_pay')[1].split('def _label')[0]
    assert "(expense.kind or '') == 'pago'" in stamp
    assert 'def _billable_of' in take
    assert "('scan_no', '=', expense.scan_no" not in take
    owned = take.split('def _billable_of')[1].split('def _doc_names')[0]
    assert 'not found.source_line_id' not in owned
    assert "found.source_line_id == line.id" in owned
    assert "_account_state() == 'posted'" in owned
    one = take.split('def _take_one')[1].split('def _stamp_pay')[0]
    assert one.index("_account_state() != 'open'") < one.index('rec._paper_write(vals)')
    apply = take.split('def _apply_pay')[1].split('def _purchase_tax')[0]
    assert "_account_state() == 'posted'" in apply
    assert "_account_state() != 'open'" not in apply
    assert '_copy_files(draft)' in apply
    assert '_attach_slip' in apply
    assert 'def tickets_deliver' not in door
    deliver = take.split('def _capture_deliver(')[1].split('\n    def ')[0]
    assert '_adopt_pay(batch, line, pay.id or 0)' in deliver
    assert "if line.kind != 'pago':" in deliver
    sendable = take.split('def _capture_sendable(')[1].split('\n    def ')[0]
    assert 'line.pay_for_id or line.pay_held' in sendable
    scan = (
        Path(__file__).resolve().parents[2] / 'pns_secretary' / 'common' / 'models' / 'secretary_scan_batch.py'
    ).read_text(encoding='utf-8')
    assert "'scan_no': line.id" in scan
    assert 'cover_loose_pays' not in scan
    assert 'expense_fields_from_slip' not in scan
    note = scan.split('def add_note')[1].split('class SecretaryScanBatchLine')[0]
    assert 'line._billed()' in note
    assert 'line.image' not in note
    assert 'from_slip' not in take
    assert 'def _apply_batch_pays' in take
    alone = take.split('def _apply_batch_pays')[1].split('def _pay_vals')[0]
    assert "('pay_for_id', '=', False)" in alone
    phone = (
        Path(__file__).resolve().parents[2] / 'pns_secretary'
        / 'common' / 'static' / 'src' / 'app' / 'js' / 'app.js'
    ).read_text(encoding='utf-8')
    assert 'ticket_from_slip' not in phone
    assert 'pay-loose' not in phone
    assert "'pago'" not in phone.split('function rowsToSend')[1].split('async function sendBatch')[0]
    drop = take.split('def unlink(')[1].split('\n    def ')[0]
    assert "('res_model', '=', self._name)" in drop
    assert "('res_id', 'in', self.ids)" in drop
    clear = take.split('def _clear_loose_files')[1].split('\n    def ')[0]
    assert 'loose.unlink()' in clear
    assert "endswith(('.zip', '.json', '.txt'))" not in clear
    assert "('type', '!=', 'url')" not in clear
