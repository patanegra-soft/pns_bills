# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""Billable tools → Create from PDF: text when the PDF has it, pictures when scanned."""
import importlib.util
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TICKET = (_ROOT / 'common' / 'models' / 'bill_ticket.py').read_text(encoding='utf-8')
_VIEWS = (_ROOT / 'common' / 'views' / 'bill_ticket_views.xml').read_text(encoding='utf-8')
_ACL = (_ROOT / 'common' / 'security' / 'ir.model.access.csv').read_text(encoding='utf-8')
_OWL1 = (
    _ROOT / 'stacks' / 'owl1' / 'pns_bills' / 'static' / 'src' / 'js' / 'bill_ticket_tools_v14.js'
).read_text(encoding='utf-8')
_OWL2 = (
    _ROOT / 'stacks' / 'owl2' / 'pns_bills' / 'static' / 'src' / 'js' / 'bill_ticket_tools.js'
).read_text(encoding='utf-8')
_OWL3 = (
    _ROOT / 'stacks' / 'owl3' / 'pns_bills' / 'static' / 'src' / 'js' / 'bill_ticket_tools.js'
).read_text(encoding='utf-8')


def test_the_pdf_is_read_with_the_shared_piece_in_pns_base():
    """Text or page pictures come from pns_base; the vision is this agent's own chain."""
    assert not (_ROOT / 'common' / 'utils' / 'pdf_read.py').exists()
    body = _TICKET.split('class BillTicketTools')[1].split('class BillTicketSpender')[0]
    assert 'from odoo.addons.pns_base.utils.pdf_io import pdf_pictures, pdf_text' in body
    assert 'from odoo.addons.pns_base.utils.pdf_io import renderer' in body
    assert 'from odoo.addons.pns_base.utils.pdf_io import as_picture' in body
    assert 'ocr.service' not in _TICKET


def test_the_company_id_in_the_pdf_text_counts_even_if_the_model_skips_it():
    spec = importlib.util.spec_from_file_location(
        'tax_id', _ROOT / 'common' / 'utils' / 'tax_id.py')
    tax_id = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tax_id)
    text = 'FACTURADO A ACME Ejemplo, S.L. N.º de identificación de IVA : ESB12345674 Total 9,61'
    assert 'B12345674' in tax_id.tax_tokens(text, 'ESB12345674')
    assert 'B12345674' in tax_id.tax_tokens('NIF/CIF: B-12345674', 'B12345674')
    assert 'B12345674' not in tax_id.tax_tokens('Número de factura: 123456 JUAN PEREZ', 'ESB12345674')
    body = _TICKET.split('class BillTicketTools')[1].split('class BillTicketSpender')[0]
    assert 'def _company_id_from_text(self, facts, text):' in body
    assert 'if text and facts:' in body
    assert "facts['company_vat'] = ours" in body


def test_the_wizard_says_what_the_server_lacks():
    body = _TICKET.split('class BillTicketTools')[1].split('class BillTicketSpender')[0]
    assert 'def _no_renderer_hint' in body
    assert 'install poppler-utils (pdftoppm) ' in body
    assert "hint = self._no_renderer_hint() if route == 'pictures' else ''" in body
    readme = (_ROOT / 'README.md').read_text(encoding='utf-8')
    assert 'PyMuPDF' in readme and 'poppler-utils' in readme


def test_a_picture_goes_straight_to_the_picture_route():
    body = _TICKET.split('class BillTicketTools')[1].split('class BillTicketSpender')[0]
    assert "self._read_scan('', [jpeg], 'picture')" in body
    assert '\n    def _read(' not in body
    assert "_('%s: neither a PDF nor a picture.')" in body
    assert "_('%s: created from the picture.')" in body


def test_an_empty_reading_makes_no_billable_but_a_printed_zero_does():
    body = _TICKET.split('class BillTicketTools')[1].split('class BillTicketSpender')[0]
    assert 'if not _amount_printed(ticket):' in body
    assert "_('no amount was found in it')" in body
    helper = _TICKET.split('def _amount_printed(ticket):')[1].split('\ndef ')[0]
    assert "for key in ('total', 'importe', 'base')" in helper
    assert "not in (None, '', False)" in helper
    assert 'A printed zero' in body


def test_the_old_pdf_list_actions_are_gone():
    """Joining attachments into one PDF is pns_dossier's job now."""
    assert 'action_bundle_pdf' not in _TICKET
    assert 'action_server_bundle_pdf' not in _VIEWS
    assert not (_ROOT / 'common' / 'views' / 'account_move_views.xml').exists()
    move = (_ROOT / 'common' / 'models' / 'account_move.py').read_text(encoding='utf-8')
    assert 'action_bundle_pdf' not in move


def test_the_expense_account_picker_searches_by_words():
    account = (_ROOT / 'common' / 'models' / 'account_account.py').read_text(encoding='utf-8')
    assert "FLAG = 'bill_account_words'" in account
    assert "['|', ('code', 'ilike', word), ('name', 'ilike', word)]" in account
    # Odoo 14 does not inherit @api.model on an override: without it the
    # RPC expects record ids and dies with IndexError on the picker.
    assert '    @api.model\n    def name_search(' in account
    partner = (_ROOT / 'common' / 'models' / 'res_partner.py').read_text(encoding='utf-8')
    assert '    @api.model\n    def name_search(' in partner
    assert "context=\"{'bill_account_words': 1}\"" in _VIEWS
    init = (_ROOT / 'common' / 'models' / '__init__.py').read_text(encoding='utf-8')
    assert 'from . import account_account' in init


def test_the_original_pdf_travels_to_the_bill():
    body = _TICKET.split('def _copy_files')[1].split('\n    def ')[0]
    assert "is_pdf = mime == 'application/pdf' or name.endswith('.pdf')" in body
    assert "mime = 'application/pdf'" in body


def test_reading_runs_in_the_background_and_says_its_route():
    body = _TICKET.split('class BillTicketTools')[1].split('class BillTicketSpender')[0]
    assert 'threading.Thread(' in body
    assert "'state': 'running'" in body
    assert "_('%s: created from its text.')" in body
    assert "_('%s: created from its page pictures.')" in body
    assert 'with self.env.cr.savepoint():' in body
    assert "vals['made'] = self.made + 1" in body
    form = _VIEWS.split('id="view_bill_ticket_tools_form"')[1].split('</record>')[0]
    assert 'widget="secretary_pdf_progress"' in form
    assert 'action_refresh' not in form


def test_the_wizard_reads_with_the_scan_context_and_keeps_the_pdf():
    body = _TICKET.split('class BillTicketTools')[1].split('class BillTicketSpender')[0]
    assert "self.env['bill.ticket']._capture_message()" in body
    assert 'pictures = [] if text else pdf_pictures(raw)' in body
    assert "mimetype = 'application/pdf'" in body
    assert "'mimetype': mimetype," in body
    assert "Ticket.search([('fingerprint', '=', fp)], limit=1)" in body
    assert 'rec._publish()' in body


def test_tools_button_on_the_billable_list():
    assert "this.modelName !== 'bill.ticket'" in _OWL1
    assert 'pns_bills.action_bill_ticket_tools' in _OWL1
    assert 'resModel === "bill.ticket"' in _OWL2
    assert 'resModel === "bill.ticket"' in _OWL3
    # Owl 3: a template only sees ``this``, and props are not declared statically.
    assert 'onSelected.bind="this.openWizard"' in _OWL3
    assert 't-out="this.toolsLabel"' in _OWL3
    assert 't-esc' not in _OWL3 and 'static props' not in _OWL3
    action = _VIEWS.split('id="action_bill_ticket_tools"')[1].split('</record>')[0]
    assert '>bill.ticket.tools<' in action
    assert 'view_bill_ticket_tools_form' in action
    assert 'Export JSON' not in _VIEWS
    assert 'Import JSON' not in _VIEWS
    assert '<record id="action_server_export"' not in _VIEWS
    assert '<record id="action_server_import"' not in _VIEWS
    assert 'action_create_from_pdf' in _VIEWS
    assert 'widget="secretary_file_drop"' in _VIEWS
    assert 'model_bill_ticket_tools' in _ACL
    assert 'model_bill_ticket_tools_menu' not in _ACL
    assert 'model_bill_ticket_import' not in _ACL


def test_spanish():
    for po in (
        _ROOT / 'stacks' / 'owl1' / 'pns_bills' / 'i18n' / 'es.po',
        _ROOT / 'stacks' / 'owl2' / 'pns_bills' / 'i18n' / 'es.po',
    ):
        text = po.read_text(encoding='utf-8')
        assert 'msgid "Create from PDF or picture"\nmsgstr "Crear desde PDF o imagen"' in text
        assert 'msgid "Billable tools"\nmsgstr "Herramientas de facturables"' in text
        assert 'msgid "Refresh"' not in text
        assert 'msgid "%s: created from its text."\nmsgstr "%s: creado desde su texto."' in text
        assert 'msgid "%s: created."' not in text
