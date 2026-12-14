# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""The web perimeter: whoever calls over RPC only reaches what is theirs."""
import ast
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_COMMON = _ROOT / 'common'
_SOURCE = (_COMMON / 'models' / 'bill_ticket.py').read_text(encoding='utf-8')
_TREE = ast.parse(_SOURCE)
# ORM overrides end in super(), which checks the right and undoes the call.
_ORM = {'create', 'write', 'unlink', 'read'}


def _classes():
    return [node for node in _TREE.body if isinstance(node, ast.ClassDef)]


def _methods(cls):
    return [node for node in cls.body if isinstance(node, ast.FunctionDef)]


def _method(cls_name, name):
    cls = next(cls for cls in _classes() if cls.name == cls_name)
    node = next(node for node in _methods(cls) if node.name == name)
    return ast.get_source_segment(_SOURCE, node)


def _manifest(stack):
    path = _ROOT / 'stacks' / stack / 'pns_bills' / '__manifest__.py'
    return ast.literal_eval(path.read_text(encoding='utf-8'))


def test_a_public_method_checks_the_caller_before_sudo():
    for cls in _classes():
        for node in _methods(cls):
            if node.name.startswith('_') or node.name in _ORM:
                continue
            body = ast.get_source_segment(_SOURCE, node)
            if 'sudo()' not in body:
                continue
            assert 'check_access(self, ' in body, (cls.name, node.name)
            assert body.index('check_access(self, ') < body.index('sudo()'), (cls.name, node.name)


def test_linking_payments_asks_for_the_write_right_first():
    for name in ('action_link_pays', 'action_unlink_pays'):
        body = _method('BillTicket', name)
        first = body.index("check_access(self, 'write')")
        assert first < body.index('sudo()'), name
        assert first < body.index("env['bill.ticket.link'].create("), name


def test_the_phone_hooks_are_not_reachable_over_rpc():
    public = {node.name for node in _methods(next(c for c in _classes() if c.name == 'BillTicket'))
              if not node.name.startswith('_')}
    for name in ('take_tickets', 'apply_batch_pays', 'offered_on_phone'):
        assert name not in public, name
        assert '.%s(' % name not in _SOURCE, name


def test_only_billing_or_the_system_creates_a_billable():
    create = _method('BillTicket', 'create')
    assert 'not self.env.su' in create
    guard = create.index("has_group('account.group_account_invoice')")
    assert guard < create.index('raise AccessError(') < create.index('super().create(')
    # The phone files its tickets as the system.
    take = _method('BillTicket', '_take_one')
    first = [line.strip() for line in take.splitlines()[1:] if line.strip()][0]
    assert first == 'self = self.sudo()'


def test_the_file_tool_reads_and_drops_only_what_this_user_added():
    start = _method('BillTicketTools', 'action_create_from_pdf')
    for rule in ('att.create_uid != self.env.user',
                 'att.res_model not in (False, self._name)',
                 'att.res_id not in (0, self.id)'):
        assert rule in start, rule
    checked = start.index("check_access(self.pdf_ids, 'read')")
    assert start.index('att.create_uid') < checked < start.index("'state': 'running'")
    step = _method('BillTicketTools', '_step')
    assert 'att.unlink()' in step
    assert 'sudo()' not in step


def test_a_new_vendor_leaves_the_contact_origin_alone():
    # The origin of a contact comes from another module, when there is one; a ticket is not one.
    assert 'source_id' not in _SOURCE and 'utm' not in _SOURCE
    assert not (_COMMON / 'data' / 'utm_source_data.xml').exists()
    for stack in ('owl1', 'owl2', 'owl3'):
        assert 'utm' not in _manifest(stack)['depends'], stack
