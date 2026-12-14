# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""Vendor bills that were born from a billable."""

from odoo import fields, models


class AccountMove(models.Model):
    _inherit = 'account.move'

    bill_from_ticket = fields.Boolean(
        string='From tickets', index=True, copy=False,
    )

    def action_post(self):
        """Posting the bill is when the camera photo can shrink."""
        res = super().action_post()
        self._shrink_ticket_photos()
        return res

    def _shrink_ticket_photos(self):
        posted = self.filtered(lambda move: move.state == 'posted')
        if not posted:
            return
        tickets = self.env['bill.ticket'].sudo().search([
            ('move_id', 'in', posted.ids),
        ])
        tickets._shrink_billed_photos()

    def unlink(self):
        """Dropping a draft bill frees the ticket. The ticket stays."""
        tickets = self.env['bill.ticket'].sudo().search([
            ('move_id', 'in', self.ids),
        ])
        if tickets:
            tickets.write({'billed_at': False, 'to_bill': True})
        return super().unlink()
