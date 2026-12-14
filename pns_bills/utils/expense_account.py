# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""Optional start of the account code shown when billing a ticket.

Empty means the picker lists every account. A client module that knows
the chart may write a value here if nobody has set one. This module
does not know which chart is in use.
"""

ICP_EXPENSE_PREFIX = 'pns_bills.expense_account_prefix'
ICP_RECENT_LIMIT = 'pns_bills.recent_expense_accounts_limit'
DEFAULT_RECENT_LIMIT = 20


def expense_account_prefix(env):
    raw = env['ir.config_parameter'].sudo().get_param(ICP_EXPENSE_PREFIX)
    if raw in (None, False):
        return ''
    return str(raw).strip()


def recent_account_limit(env):
    """How many used accounts Recent keeps. Empty or zero stays at 20."""
    raw = env['ir.config_parameter'].sudo().get_param(ICP_RECENT_LIMIT)
    try:
        number = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_RECENT_LIMIT
    if number < 1:
        return DEFAULT_RECENT_LIMIT
    return number
