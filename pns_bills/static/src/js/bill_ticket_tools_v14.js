/**
 * Tools button on the billables list (Odoo 14-15, drawn by pns_base): create billables from PDFs or pictures.
 *
 * SPDX-License-Identifier: Apache-2.0
 * Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
 */
odoo.define('pns_bills.bill_ticket_tools', function (require) {
    "use strict";

    var tools = require('pns_base.tools');
    var _t = require('web.core')._t;

    tools.add('pns_bills.bill_ticket_tools', {
        model: 'bill.ticket',
        action: 'pns_bills.action_bill_ticket_tools',
        title: function () { return _t("Billable tools"); },
    });
});
