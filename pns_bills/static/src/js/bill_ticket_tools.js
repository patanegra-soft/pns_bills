/** @odoo-module **/
/**
 * Tools in the gear menu of the billables list: create billables from PDFs or pictures.
 *
 * Odoo 14 version: bill_ticket_tools_v14.js.
 *
 * SPDX-License-Identifier: Apache-2.0
 * Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
 */
import { registry } from "@web/core/registry";
import { Component, xml } from "@odoo/owl";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { _t } from "@web/core/l10n/translation";

class BillToolsCogItem extends Component {
    static template = xml`<DropdownItem onSelected.bind="openWizard"><i class="fa fa-cog me-2"></i> <t t-esc="toolsLabel"/></DropdownItem>`;
    static components = { DropdownItem };
    static props = {};

    get toolsLabel() {
        return _t("Tools");
    }

    openWizard() {
        this.env.services.action.doAction("pns_bills.action_bill_ticket_tools");
    }
}

registry.category("cogMenu").add("bill_ticket_tools", {
    Component: BillToolsCogItem,
    groupNumber: 20,
    isDisplayed: (env) => (
        env.config.viewType === "list"
        && env.searchModel?.resModel === "bill.ticket"
    ),
});
