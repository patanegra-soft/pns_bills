# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
# Odoo 15: the owl1 module with this manifest (i.sh, t.sh and install_flat.sh
# install it as __manifest__.py). Assets go here; 15 has no web.assets_backend
# template to inherit. The rest matches __manifest__.py.

{
    'name': 'Billables',
    'version': '15.0.1.1.23',
    'category': 'Accounting',
    'summary': 'Tickets, receipts and bills someone handed in, waiting for the accountant.',
    'description': """
Billables for the Patanegra Soft Suite.

Whoever captures (the phone, a PDF or a picture) hands in tickets, receipts
and bills; the accountant posts them as always, by hand or with a drafted
bill, and the row keeps the link to the bill. Capture and posting stay apart.
The ticket pile of the Secretary walkie files here. A document kind of Scans.
On install and on each update it imports what is left of Secretary's old
tickets, with their files, messages and followers.
""",
    'author': 'PATANEGRA Soft',
    'website': 'https://github.com/patanegra-soft/pns_bills',
    # Apache License 2.0 — see LICENSE file
    'license': 'Other OSI approved licence',
    'depends': ['mail', 'account', 'pns_base', 'pns_ai_mcp', 'pns_scan', 'pns_secretary'],
    'assets': {
        'web.assets_backend': [
            'pns_bills/static/src/css/bill_ticket.css',
            'pns_bills/static/src/js/bill_ticket_tools_v14.js',
        ],
    },
    'data': [
        'security/ir.model.access.csv',
        'security/bill_ticket_security.xml',
        'views/bill_ticket_views.xml',
        'views/res_config_settings_views.xml',
        'data/bill_ticket_data.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
}
