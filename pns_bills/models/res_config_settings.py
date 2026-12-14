# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""The expense accounts the bill wizard offers."""

from odoo import api, fields, models

from ..utils.expense_account import (
    ICP_EXPENSE_PREFIX, ICP_RECENT_LIMIT, expense_account_prefix,
    recent_account_limit,
)
from ..utils.pay_link import ICP_PAY_MINUTES, NEAR_MINUTES, pay_minutes


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    bill_expense_account_prefix = fields.Char(
        string='Expense account prefix',
        help='If set, the billable account list only shows accounts whose '
             'code starts with this. Empty shows every account.',
    )
    bill_recent_account_limit = fields.Integer(
        string='Recent accounts',
        default=20,
        help='How many expense accounts Recent shows, from the latest bills made from billables. '
             'The list is shown in account order.',
    )
    bill_pay_link_minutes = fields.Integer(
        string='Payment and ticket apart (minutes)',
        default=NEAR_MINUTES,
        help='A card slip and a ticket of the same amount, day and place are one payment '
             'when their printed times are at most this many minutes apart, either way.',
    )

    @api.model
    def get_values(self):
        res = super().get_values()
        res.update({
            'bill_expense_account_prefix': expense_account_prefix(self.env),
            'bill_recent_account_limit': recent_account_limit(self.env),
            'bill_pay_link_minutes': pay_minutes(self.env),
        })
        return res

    def set_values(self):
        super().set_values()
        ICP = self.env['ir.config_parameter'].sudo()
        ICP.set_param(ICP_EXPENSE_PREFIX, (self.bill_expense_account_prefix or '').strip())
        ICP.set_param(ICP_RECENT_LIMIT, str(self.bill_recent_account_limit or 0))
        ICP.set_param(ICP_PAY_MINUTES, str(self.bill_pay_link_minutes or 0))
