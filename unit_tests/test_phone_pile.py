# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""The walkie's ticket pile, as Billables answers it."""
import ast
import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_COMMON = _ROOT / 'common'
_SECRETARY = _ROOT.parent / 'pns_secretary' / 'common'
if not _SECRETARY.is_dir():
    pytest.skip('pns_secretary is not next to this module', allow_module_level=True)
_TICKET = (_COMMON / 'models' / 'bill_ticket.py').read_text(encoding='utf-8')
_BATCH = (_SECRETARY / 'models' / 'secretary_scan_batch.py').read_text(encoding='utf-8')
_JS = (_SECRETARY / 'static' / 'src' / 'app' / 'js' / 'app.js').read_text(encoding='utf-8')


def _body(src, name):
    return src.split('def %s(' % name)[1].split('\n    def ')[0]


def test_tickets_plug_in_with_the_same_reading():
    assert '_secretary_capture_context = SCAN_CONTEXT_CODE' in _TICKET
    assert "('code', '=', SCAN_CONTEXT_CODE)" in _body(_TICKET, '_capture_message')
    saved = _body(_TICKET, '_capture_save')
    assert 'peel_ticket_readings' in saved
    assert '_capture_sheets(line, ' in saved
    assert '_store_sheets' in _body(_BATCH, '_capture_sheets')


def test_the_ticket_keeps_the_last_pin_of_the_pile():
    publish = _TICKET.split('def _publish')[1].split('def _attach_slip')[0]
    assert '_copy_last_place' in publish
    assert '_copy_place(expense' not in publish
    # An empty recordset is falsy: ``if Line`` never reached the pin.
    assert 'if Line and' not in _TICKET
    assert 'if not Line or' not in _TICKET
    scan = _TICKET.split('def _scan_line')[1].split('def _publish')[0]
    assert 'if Line is None or not self.source_line_id' in scan
    assert 'if expense:' in publish
    assert '_capture_pinned(line)' in _BATCH.split('def pin_later')[1].split('def last_place_line')[0]
    assert '_copy_last_place(line.batch_id)' in _body(_TICKET, '_capture_pinned')


def test_the_ticket_does_not_keep_old_map_links():
    clear = _body(_TICKET, '_clear_loose_files')
    assert "('type', '!=', 'url')" not in clear
    same = _TICKET.split('if rec.fingerprint == fp:')[1].split('vals = rec._document_vals')[0]
    assert '_drop_capture_links()' in same


def test_billables_ask_secretarys_chain_for_the_decision():
    ask = _body(_TICKET, '_ask_decision')
    assert "['ai.execution.engine'].sudo()._choose(" in ask
    assert 'SECRETARY_AGENT_CODE' in ask
    assert "('protocol'" not in _TICKET
    assert '_decision_model_name' not in _TICKET


def test_the_phone_offers_tickets_on_the_odoo_right():
    """Capture is Internal User. Making the bill stays with Accounting."""
    door = _body(_TICKET, '_offered_on_phone')
    # Odoo 20 has no check_access_rights; the pns_base helper asks every series.
    assert 'check_access_rights' not in door
    assert "check_access(Model, 'create')" in door
    assert 'self._offered_on_phone(user)' in _body(_TICKET, '_capture_offered')
    acl = (_COMMON / 'security' / 'ir.model.access.csv').read_text(encoding='utf-8')
    bill = [line for line in acl.splitlines() if 'model_bill_ticket_bill,' in line]
    assert bill
    assert all('account.group_account_' in line for line in bill)


def test_a_user_change_blinks_and_does_not_touch_the_billable():
    assert '_apply_pay' not in _body(_TICKET, '_link_pay')
    assert 'sync_scanned_line' not in _BATCH.split('def _save_read')[1].split('def _line_of')[0]
    js = _JS.split('async function linkRows')[1].split('function runMarked')[0]
    assert 'markPileDirty(li)' in js


def test_ticket_text_follows_the_session_csv():
    share = _body(_TICKET, '_phone_share')
    assert "'%s: %s' % (key, text)" in share
    assert "_amount_bit(fields.get('total'))" in share
    assert "'numeric': [key in ('cantidad', 'importe') for key in head]" in share
    assert "'_ticket'" in share


def test_a_ticket_card_is_the_cleaned_object():
    """The photo is the original. The card is the same object as the JSON."""
    prompt = (
        _COMMON / 'ai' / 'contexts' / 'domain'
        / 'bill_ticket_reading' / 'bill_ticket_reading.xml'
    ).read_text(encoding='utf-8')
    assert 'cantidad, texto and importe' in prompt
    assert 'medio (how it was paid' in prompt
    assert 'debito_credito' not in prompt
    assert 'closed debit or credit' in prompt
    assert 'Nothing else belongs on that line' in prompt
    assert 'Keys, omit any that are not printed' not in prompt
    assert 'Then the words' not in prompt
    face = _body(_TICKET, '_phone_face')
    assert "item.get('cantidad')" in face
    assert "_('Lines')" in face
    assert "_('How paid')" in face
    assert 'Debit or credit' not in face


def test_the_phone_shows_the_subkind_beside_the_kind():
    """A column right after the kind, and a labelled row on the opened ticket."""
    card = _body(_TICKET, '_capture_card')
    assert card.index("'key': 'subkind'") < card.index("'key': 'fecha'")
    assert "'subkind': _face_text(fields.get('subkind'))" in _body(_TICKET, '_capture_row')
    face = _body(_TICKET, '_phone_face')
    assert "used = {'lineas', 'subkind'}" in face
    assert "{'label': _('Subkind'), 'text': _face_text(fields['subkind'])}" in face


def test_a_hand_edit_is_not_a_second_lock():
    move = (_COMMON / 'models' / 'account_move.py').read_text(encoding='utf-8')
    assert 'secretary_push' not in move
    assert 'secretary_push' not in _TICKET
    assert 'odoo_changed' not in move


def _python_words(stack):
    words = set()
    for root in (_COMMON, _ROOT / 'stacks' / stack):
        for py in root.rglob('*.py'):
            for node in ast.walk(ast.parse(py.read_text(encoding='utf-8'))):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                        and node.func.id == '_' and node.args
                        and isinstance(node.args[0], ast.Constant)
                        and isinstance(node.args[0].value, str)):
                    words.add(node.args[0].value)
    return words


def test_every_word_the_python_says_is_in_both_catalogs():
    for stack in ('owl1', 'owl2', 'owl3'):
        po = (_ROOT / 'stacks' / stack / 'pns_bills' / 'i18n' / 'es.po').read_text(encoding='utf-8')
        ids = {
            one.replace('\\n', '\n').replace('\\"', '"')
            for one in re.findall(r'^msgid "(.*)"$', po, re.M)
        }
        missing = sorted(_python_words(stack) - ids)
        assert not missing, (stack, missing)
        assert 'msgid "PDFs or pictures"\nmsgstr "PDF o imágenes"' in po
        assert 'msgid "Billable ticket"\nmsgstr "Facturable"' in po


@pytest.mark.parametrize('stack', ('owl1', 'owl2', 'owl3'))
def test_odoo_reads_a_line_number_on_every_code_reference(stack):
    """Odoo 14 and Odoo 19 do ``int()`` on it; a bare path stops the registry."""
    po = (_ROOT / 'stacks' / stack / 'pns_bills' / 'i18n' / 'es.po').read_text(encoding='utf-8')
    bare = re.findall(r'^#: (code:\S*?)$', po, re.M)
    assert [ref for ref in bare if not re.search(r':\d+$', ref)] == []


def test_the_list_box_does_not_scroll():
    """The billable grid must not turn the list into the scroll box."""
    text = (_COMMON / 'static' / 'src' / 'css' / 'bill_ticket.css').read_text(encoding='utf-8')
    assert 'overflow-x: auto' not in text
    titles = text.split(
        '.o_list_view.o_pns_list .o_list_table th:not(.o_list_record_selector) {'
    )[1].split('}')[0]
    assert 'overflow: clip' in titles
    assert 'overflow: hidden' not in titles
