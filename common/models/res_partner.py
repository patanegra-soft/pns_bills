# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""A contact opened from a facturable can be the vendor of that ticket."""

from odoo import _, api, fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    bill_for_ticket = fields.Boolean(
        string='Use for this ticket',
        compute='_compute_bill_for_ticket',
    )

    @api.depends_context('bill_ticket_id')
    def _compute_bill_for_ticket(self):
        ticket_id = self.env.context.get('bill_ticket_id')
        for partner in self:
            partner.bill_for_ticket = bool(
                ticket_id and isinstance(partner.id, int)
            )

    @api.model
    def name_search(self, name='', args=None, operator='ilike', limit=100, domain=None):
        """Matches from the ticket first. The rest of the address book follows."""
        criteria = args if domain is None else domain
        ticket_id = self.env.context.get('bill_ticket_id')
        if not ticket_id:
            return self._name_search_super(name, criteria, operator, limit)
        ticket = self.env['bill.ticket'].browse(ticket_id).exists()
        matches = ticket._vendor_matches() if ticket else self.browse()
        needle = (name or '').strip().casefold()
        if needle:
            matches = matches.filtered(
                lambda partner: needle in (partner.display_name or '').casefold()
            )
        first = []
        seen = set()
        for partner in matches:
            if limit and len(first) >= limit:
                break
            first.append((partner.id, partner.display_name))
            seen.add(partner.id)
        if limit and len(first) >= limit:
            return first
        rest = self._name_search_super(name, criteria, operator, limit)
        for row in rest or []:
            if row[0] in seen:
                continue
            first.append(row)
            if limit and len(first) >= limit:
                break
        return first

    def _name_search_super(self, name, criteria, operator, limit):
        try:
            return super(ResPartner, self).name_search(
                name, args=criteria, operator=operator, limit=limit,
            )
        except TypeError:
            return super(ResPartner, self).name_search(
                name, domain=criteria, operator=operator, limit=limit,
            )

    def action_correct_vendor_name(self):
        """Open this contact so its name can be fixed, then come back to the list."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Correct the name'),
            'res_model': 'res.partner',
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': dict(self.env.context),
        }

    def action_use_on_ticket(self):
        """This contact is the vendor of the facturable that opened it."""
        self.ensure_one()
        ticket = self.env['bill.ticket'].browse(
            self.env.context.get('bill_ticket_id'),
        ).exists()
        if not ticket:
            return False
        ticket.vendor_id = self.id
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'bill.ticket',
            'res_id': ticket.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
        }
