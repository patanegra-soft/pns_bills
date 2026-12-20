# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""Secretary <-> Bills seam, and the install / ``-u`` take-over of old tickets.

Two things bind Secretary and Bills, and both are checked here against the live
registry, with no fixtures and no data at all (this file ships to GitHub):

1. The phone's ticket pile files into ``bill.ticket``. ``bill.ticket`` declares
   itself the capture kind ``tickets`` through ``secretary.capture.mixin``, and
   Secretary discovers it from the registry (``secretary_capture.capture_models``).
   A scan batch line of kind ``tickets`` resolves its model to ``bill.ticket``.

2. On install and on every ``-u`` the module runs
   ``bill.ticket._take_over_secretary()`` to copy any leftover rows of the old
   ``secretary.ticket`` table. That model is retired in current Secretary (two
   pns_secretary unit tests enforce its absence), so on an up-to-date database
   there is nothing to import: the hook must be a safe, idempotent no-op that
   never breaks the install and never invents rows.

Integration test (a real Odoo registry and cursor): it runs on the server through
the usual test runner, not from the laptop.
"""
from odoo.tests.common import TransactionCase, tagged

TAKEN_OVER = 'pns_bills.secretary_taken_over'
CAPTURE_CODE = 'tickets'


@tagged('post_install', '-at_install', 'pns_bills')
class TestSecretarySeam(TransactionCase):
    """The living link between Secretary's capture and bill.ticket."""

    def _capture_models(self):
        """Repeat Secretary's own discovery: concrete models by capture code."""
        found = {}
        registry = self.env.registry
        for name in registry.models:
            cls = registry[name]
            code = getattr(cls, '_secretary_capture_code', None)
            if code and not cls._abstract and not cls._transient:
                found[code] = name
        return found

    def test_tickets_pile_resolves_to_bill_ticket(self):
        """The phone's ``tickets`` pile must file into ``bill.ticket``."""
        self.assertEqual(
            self.env['bill.ticket']._secretary_capture_code, CAPTURE_CODE,
            'bill.ticket is the tickets capture kind')
        self.assertEqual(
            self._capture_models().get(CAPTURE_CODE), 'bill.ticket',
            "the phone's 'tickets' pile must resolve to bill.ticket")

    def test_takeover_is_safe_noop_when_legacy_source_gone(self):
        """New database: no ``secretary.ticket`` -> no-op, no rows, no crash, idempotent."""
        if 'secretary.ticket' in self.env:
            self.skipTest('secretary.ticket present: this database is still mid-migration')
        Bill = self.env['bill.ticket']
        icp = self.env['ir.config_parameter'].sudo()
        icp.set_param(TAKEN_OVER, '')  # replay a fresh install
        before = Bill.with_context(active_test=False).search_count([('legacy_id', '!=', False)])

        report = Bill._take_over_secretary()

        self.assertIsInstance(report, dict)
        self.assertFalse(report, 'nothing to import -> empty report')
        self.assertEqual(
            Bill.with_context(active_test=False).search_count([('legacy_id', '!=', False)]),
            before, 'no source -> no imported rows')
        self.assertEqual(icp.get_param(TAKEN_OVER), '1', 'the hook marks the take-over done')
        self.assertEqual(Bill._legacy_check(), {}, 'no source -> an empty reconciliation')

        # A second -u must neither raise nor duplicate anything.
        self.assertIsInstance(Bill._take_over_secretary(), dict)
        self.assertEqual(
            Bill.with_context(active_test=False).search_count([('legacy_id', '!=', False)]),
            before, 'a second -u imports nothing')
