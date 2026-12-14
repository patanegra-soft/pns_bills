# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""The expense-account picker of a billable finds accounts by words.

Odoo's own search takes the typed text as a code prefix or as one phrase
inside the name. A bookkeeper types ``renting grenke`` or ``material
oficina`` and expects the account whose code or name holds every word,
in any order. Only the picker that asks for it (context flag) gets this;
the rest of Odoo keeps its search.
"""
from odoo import api, models

FLAG = 'bill_account_words'


def word_domain(text):
    """Every word must be in the code or the name."""
    domain = []
    for word in (text or '').split():
        domain += ['|', ('code', 'ilike', word), ('name', 'ilike', word)]
    return domain


class AccountAccount(models.Model):
    _inherit = 'account.account'

    # ``@api.model`` is not inherited by an override on Odoo 14; without it
    # the RPC treats this as a record method and dies on the empty ids list.
    @api.model
    def name_search(self, name='', args=None, operator='ilike', limit=100, domain=None):
        criteria = args if domain is None else domain
        if not self.env.context.get(FLAG) or not (name or '').strip() \
                or operator not in ('ilike', '=ilike', 'like', '=like', '='):
            return self._name_search_super(name, criteria, operator, limit)
        # No explicit order: the model's own is by code, and on Odoo 19
        # ``code`` is computed per company, not a column to sort by.
        found = self.search(word_domain(name) + list(criteria or []), limit=limit)
        return [(account.id, account.display_name) for account in found]

    def _name_search_super(self, name, criteria, operator, limit):
        try:
            return super(AccountAccount, self).name_search(
                name, args=criteria, operator=operator, limit=limit,
            )
        except TypeError:
            return super(AccountAccount, self).name_search(
                name, domain=criteria, operator=operator, limit=limit,
            )
