# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""Module shape and the import of Secretary's tickets: nothing a ticket holds stays behind."""
import ast
import filecmp
import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_COMMON = _ROOT / 'common'
_STACKS = ('owl1', 'owl2', 'owl3')


def _manifest(stack):
    path = _ROOT / 'stacks' / stack / 'pns_bills' / '__manifest__.py'
    return ast.literal_eval(path.read_text(encoding='utf-8'))


def _read(*parts):
    return _COMMON.joinpath(*parts).read_text(encoding='utf-8')


def _body(source, name):
    return source.split('    def %s(' % name, 1)[1].split('\n    def ', 1)[0]


def test_the_stacks_are_the_same_addon_and_its_data_exists():
    assert _manifest('owl2') == _manifest('owl3')
    one, two = _manifest('owl1'), _manifest('owl2')
    # Odoo 14 loads assets from a view; Odoo 17+ from the manifest.
    assert one.pop('data') == ['views/assets.xml'] + two.pop('data')
    assert 'assets' not in one and two.pop('assets')
    assert one == two
    # Outside static/src owl3 is byte-identical to owl2.
    same = filecmp.dircmp(_ROOT / 'stacks' / 'owl2' / 'pns_bills', _ROOT / 'stacks' / 'owl3' / 'pns_bills')
    assert not same.diff_files and not same.left_only and not same.right_only
    for sub in ('i18n', 'views'):
        inner = same.subdirs[sub]
        assert not inner.diff_files and not inner.left_only and not inner.right_only, sub
    for stack in _STACKS:
        info = _manifest(stack)
        assert info['depends'] == [
            'mail', 'account', 'pns_base', 'pns_ai_mcp', 'pns_scan', 'pns_secretary',
        ]
        assert 'post_init_hook' not in info
        for rel in info['data']:
            own = _ROOT / 'stacks' / stack / 'pns_bills' / rel
            assert own.exists() or (_COMMON / rel).exists(), (stack, rel)
        for rel in info.get('assets', {}).get('web.assets_backend', []):
            rel = rel.split('/', 1)[1]
            own = _ROOT / 'stacks' / stack / 'pns_bills' / rel
            assert own.exists() or (_COMMON / rel).exists(), (stack, rel)
    assert not (_COMMON / 'hooks.py').exists()
    assert not list(_ROOT.rglob('migrations'))


def test_the_model_is_a_kind_of_scans_with_its_own_name():
    source = _read('models', 'bill_ticket.py')
    assert "_name = 'bill.ticket'" in source
    assert "'scan.kind.mixin'" in source
    # In Scans each person sees their own tickets; the billing administrator sees them all.
    assert "_scan_manager_group = 'account.group_account_manager'" in source
    # The phone's ticket pile files here; Secretary's old table is no capture kind any more.
    assert "'secretary.capture.mixin'" in source
    assert "_secretary_capture_code = 'tickets'" in source
    assert 'legacy_id = fields.Integer(' in source


def test_the_import_copies_what_hangs_from_a_ticket_and_can_run_again():
    source = _read('models', 'bill_ticket_legacy.py')
    # Which fields: read from both models, never a list by hand.
    pick = _body(source, '_legacy_fields')
    assert 'Old._fields.items()' in pick and 'self._fields.get(name)' in pick
    for chosen in (pick, _body(source, '_legacy_values'), _body(source, '_import_legacy')):
        assert not re.search(r"'(sent_at|amount_total|fingerprint|move_id)'", chosen)
    run = _body(source, '_import_legacy')
    assert "search([('legacy_id', '!=', False)])" in run and 'if old.id in done:' in run
    assert 'legacy_id=old.id' in run
    assert 'create_date' in run and 'write_date' in run
    hanging = _body(source, '_legacy_hanging')
    # The image and the PDF are attachments of a field: a plain search hides them.
    assert '_EVERY_ATTACHMENT' in hanging
    assert "('res_field', '!=', False)" in source
    for model in ("'mail.message'", "'mail.tracking.value'", "'mail.followers'", "'mail.activity'"):
        assert model in hanging, model
    assert 'copied.get(att, att)' in hanging
    assert "'parent_id'" in hanging
    # No new messages, followers or notices while copying.
    for key in ('tracking_disable', 'mail_create_nolog', 'mail_create_nosubscribe'):
        assert "'%s': True" % key in source


def test_the_count_puts_old_and_new_side_by_side():
    check = _body(_read('models', 'bill_ticket_legacy.py'), '_legacy_check')
    for key in ("'tickets'", "'total'", "'with_bill'", "'attachments'", "'messages'",
                "'followers'", "'activities'", "'missing'"):
        assert key in check, key
    assert "report['same']" in check


def test_install_and_every_update_take_over_from_secretary():
    data = _read('data', 'bill_ticket_data.xml')
    assert '<data noupdate="0">' in data
    assert '<function model="bill.ticket" name="_take_over_secretary"/>' in data
    assert "eval=\"[True, 'pns_bills']\"" in data
    source = _read('models', 'bill_ticket_legacy.py')
    take = _body(source, '_take_over_secretary')
    # Not while Secretary still files the tickets: its piles would keep the old numbers.
    assert "getattr(type(Old), '_secretary_capture_code', None)" in take
    assert take.index('_import_legacy()') < take.index('icp.get_param(TAKEN_OVER)')
    assert take.index('icp.get_param(TAKEN_OVER)') < take.index('_legacy_piles()')
    assert 'icp.set_param(TAKEN_OVER' in take
    piles = _body(source, '_legacy_piles')
    assert 'batch.capture_kind = %s' in piles and 'line.track_id = moved.old_id' in piles
    assert 'self._secretary_capture_code' in piles
    bills = _body(source, '_legacy_bills')
    assert 'secretary_from_ticket IS TRUE' in bills
    assert "('pns_secretary.expense_account_prefix', ICP_EXPENSE_PREFIX)" in source
    assert 'not icp.get_param(new_key)' in take


def test_the_accountant_works_here_and_the_menu_is_no_longer_for_admins():
    acl = [row for row in _read('security', 'ir.model.access.csv').splitlines()[1:] if row.strip()]
    assert ('access_bill_ticket_invoice,bill.ticket.invoice,model_bill_ticket,'
            'account.group_account_invoice,1,1,1,1') in acl
    assert ('access_bill_ticket_user,bill.ticket.user,model_bill_ticket,'
            'base.group_user,0,0,1,0') in acl
    views = _read('views', 'bill_ticket_views.xml')
    assert '<menuitem' not in views
    menu = views.split('<record id="menu_bill_ticket" model="ir.ui.menu">', 1)[1].split('</record>', 1)[0]
    assert 'ref="account.menu_finance_payables"' in menu
    assert '<field name="name">Billable</field>' in menu
    assert '<field name="groups_id" eval="[(5, 0, 0)]"/>' in menu


def _view_terms():
    xml = _read('views', 'bill_ticket_views.xml')
    return set(re.findall(r'(?:string|sum)="([^"]+)"', xml))


@pytest.mark.parametrize('stack', _STACKS)
def test_spanish_catalog_is_complete_and_has_no_duplicates(stack):
    polib = pytest.importorskip('polib')
    folder = _ROOT / 'stacks' / stack / 'pns_bills' / 'i18n'
    entries = polib.pofile(str(folder / 'es.po'))
    ids = [entry.msgid for entry in entries]
    assert len(ids) == len(set(ids))
    assert all(entry.msgstr for entry in entries)
    missing = _view_terms() - set(ids)
    assert not missing, missing
    assert [path.name for path in folder.glob('*.po')] == ['es.po']


def test_every_ticket_has_its_row_in_scans():
    source = _read('models', 'bill_ticket.py')
    assert "'scan.document', string='Row in Scans'" in source
    # Born once the photos are on it, changed and dropped: the row follows the ticket.
    # It is a witness and never stops it.
    assert '_scan_witness' not in _body(source, 'create')
    assert 'self._scan_witness()' in _body(source, '_publish')
    assert 'self._scan_witness()' in _body(source, 'write')
    assert 'self.sudo().scan_id._scan_discarded()' in _body(source, 'unlink')
    witness = _body(source, '_scan_witness')
    assert 'with self.env.cr.savepoint():' in witness and 'except Exception:' in witness
    one = _body(source, '_scan_witness_one')
    assert 'user=self.sender_id, when=self.sent_at' in one
    assert 'self.scan_id._scan_converted(self.move_id)' in one
    # What was handed in: originals and the map pin; the reading is the JSON, billed or not.
    assert 'links=links' in one and 'self.scan_id._scan_add(files, links)' in one
    assert 'self._scan_json()' in one and 'scan_reading' not in one
    # The reading is what was read: no photo, no ids of the pile.
    reading = _body(source, '_scan_json')
    assert "{'kind': stored.get('kind'), 'fields': stored.get('fields') or {}}" in reading
    assert "'image'" not in reading
    originals = _body(source, '_scan_originals')
    assert "('res_field', '=', False)" in originals and "att.type == 'url'" in originals
    assert 'document_pdf' not in originals
    # Scans keeps its photos small by itself; the ticket only shrinks its own.
    assert 'scan_id' not in _body(source, '_shrink_billed_photos')
    # The tickets from before Scans get theirs in the update.
    data = _read('data', 'bill_ticket_data.xml')
    assert data.index('name="_take_over_secretary"') < data.index('name="_scan_missing"')


def test_a_failed_reread_is_told_to_scans():
    """Scans decides what a failed try does to its row: Error, or a note on a read row."""
    source = _read('models', 'bill_ticket.py')
    told = _body(source, '_scan_not_read')
    assert 'rec.scan_id._scan_failed(reason)' in told
    assert 'with rec.env.cr.savepoint():' in told and '_logger.warning(' in told
    # Every "was not read" of a billable tells Scans the same reason first.
    sentence = "_('%s was not read (%s).')"
    spots = source.split(sentence)[:-1]
    assert len(spots) >= 5
    for before in spots:
        tail = before.rsplit('\n', 4)
        assert '._scan_not_read(why)' in '\n'.join(tail[1:]), tail[-1]


def test_a_file_the_tools_could_not_read_stays_in_scans():
    source = _read('models', 'bill_ticket.py')
    tools = source.split('class BillTicketTools(')[1].split('\nclass ')[0]
    take = ast.parse('class T:\n    def _take_pdf(' + tools.split('    def _take_pdf(')[1].split('\n    def ')[0])
    returns = [node.value for node in ast.walk(take) if isinstance(node, ast.Return)]
    assert len(returns) == 7
    for value in returns:
        line, ticket, why = value.elts
        sentence = ast.unparse(line)
        if ast.unparse(ticket) == 'rec' or 'already stored' in sentence:
            assert ast.unparse(why) == "''", sentence
        else:
            # Not read: the reason goes back with it, for Scans.
            assert isinstance(why, ast.Name), sentence
    step = tools.split('    def _step(')[1].split('\n    def ')[0]
    assert step.index('self._scan_unread_file(att, why)') < step.index('att.unlink()')
    assert "why = _('unexpected error')" in step
    kept = tools.split('    def _scan_unread_file(')[1].split('\n    def ')[0]
    assert "self.env['scan.document']._scan_receive(" in kept
    assert "'bill.ticket', [(att.name or 'invoice', raw, mimetype)]" in kept
    assert "door=_('File import'), user=self.env.user" in kept
    assert 'scan._scan_failed(why)' in kept
    assert 'with self.env.cr.savepoint():' in kept and '_logger.warning(' in kept


def test_nothing_comes_from_secretary_s_controller():
    """Secretary's controller is its own. A capture kind takes the public utils."""
    found = [
        path.name for path in _COMMON.rglob('*.py')
        if 'pns_secretary.controllers' in path.read_text(encoding='utf-8')
    ]
    assert found == []


def test_billables_are_a_tab_in_scans():
    """Scans lists every kind; billables keep their own columns in a tab of their own."""
    views = _read('views', 'bill_ticket_views.xml')
    tab = views.split('id="menu_scan_bill_ticket"', 1)[1].split('</record>', 1)[0]
    assert 'ref="pns_scan.menu_scan_root"' in tab
    assert 'ref="action_bill_ticket"' in tab
    # Who sees it is who reads billables: no group of its own.
    assert 'groups_id' not in tab
    for stack in _STACKS:
        assert 'pns_scan' in _manifest(stack)['depends']


def test_each_one_sees_their_own_billables():
    """A billable is one person's expense: a rule keeps it to who sent or paid it.

    The group that manages billables in Scans sees them all, the same group as here.
    """
    rules = _read('security', 'bill_ticket_security.xml')
    own = rules.split('id="rule_bill_ticket_own"', 1)[1].split('</record>', 1)[0]
    assert "('sender_id', '=', user.id)" in own and "('spender_id', '=', user.id)" in own
    assert "ref('base.group_user')" in own
    manager = rules.split('id="rule_bill_ticket_manager"', 1)[1].split('</record>', 1)[0]
    group = re.search(r"_scan_manager_group = '([^']+)'", _read('models', 'bill_ticket.py')).group(1)
    assert "ref('%s')" % group in manager
    for stack in _STACKS:
        assert 'security/bill_ticket_security.xml' in _manifest(stack)['data']
