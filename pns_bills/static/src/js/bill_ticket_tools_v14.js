/**
 * Tools button on the billables list (Odoo 14): create billables from PDFs or pictures.
 *
 * SPDX-License-Identifier: Apache-2.0
 * Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
 */
odoo.define('pns_bills.bill_ticket_tools', function (require) {
    "use strict";

    const ListController = require('web.ListController');
    const { _t } = require('web.core');

    ListController.include({
        renderButtons: function () {
            this._super.apply(this, arguments);
            if (this.modelName !== 'bill.ticket') {
                return;
            }
            if (!this.$buttons || typeof this.$buttons !== 'object' || !this.$buttons.length) {
                return;
            }
            const self = this;
            const $toolsBtn = $('<button>', {
                type: 'button',
                class: 'btn btn-secondary o_mcp_btn_sm',
                html: "<i class='fa fa-cog'></i> " + _t("Tools"),
                title: _t("Billable tools"),
                style: 'margin-left: 4px;',
                click: function () {
                    self.do_action('pns_bills.action_bill_ticket_tools');
                },
            });
            self.$buttons.append($toolsBtn);
        },
    });
});
