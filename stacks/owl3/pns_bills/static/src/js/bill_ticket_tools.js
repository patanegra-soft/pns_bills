/** @odoo-module **/
/**
 * Tools in the gear menu of the billables list: create billables from PDFs or pictures.
 *
 * Odoo 14 version: bill_ticket_tools_v14.js.
 *
 * SPDX-License-Identifier: Apache-2.0
 * Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
 */
import { addTools } from "@pns_base/js/pns_tools";

addTools("bill_ticket_tools", { model: "bill.ticket", action: "pns_bills.action_bill_ticket_tools" });
