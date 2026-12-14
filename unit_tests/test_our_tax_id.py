# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""The company's tax id is taken from whatever label the paper used."""
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / 'common'))

from utils.tax_id import (  # noqa: E402
    reading_for_phone, seller_candidates, tax_candidates, tax_tokens,
    without_company_tax_id,
)

_OURS = 'B98765432'
_TICKET = (_ROOT / 'common' / 'models' / 'bill_ticket.py').read_text(
    encoding='utf-8',
)


def test_a_labeled_value_still_yields_the_id():
    assert tax_tokens('B-98765432') == [_OURS]
    assert tax_tokens('ES B98765432') == [_OURS]
    assert tax_tokens('Hotel de Turismo') == []


def test_a_vat_field_counts_even_when_it_is_not_a_spanish_id():
    found = tax_candidates({'vat': 'DE 123 456 789'})
    assert [token for _path, _text, token in found] == ['DE123456789']


def test_destinatario_is_a_candidate_next_to_the_seller():
    found = tax_candidates({
        'emisor': 'Hotel',
        'nif': 'A11223344',
        'cif_destinatario': 'B-98765432',
        'nota': 'B98765432',
    })
    paths = [path for path, _text, _token in found]
    assert 'cif_destinatario' in paths
    assert 'nif' in paths
    assert 'nota' not in paths
    ours = [path for path, _text, token in found if token == _OURS]
    assert ours == ['cif_destinatario']


def test_the_company_id_is_equality_and_the_rest_is_the_seller():
    """The company id is a match. One other id is the establishment."""
    fields = {
        'nif': 'A11223344',
        'cif_destinatario': 'B\u201198765432',
    }
    ours = [path for path, _text, token in tax_candidates(fields, _OURS) if token == _OURS]
    assert ours == ['cif_destinatario']
    left = seller_candidates(fields, _OURS)
    assert [token for _path, _text, token in left] == ['A11223344']
    company = _TICKET.split('def _our_tax_id')[1].split('def _seller_tax_id')[0]
    assert '_choose_seller_tax_id' not in company
    assert 'token == ours' in company
    seller = _TICKET.split('def _seller_tax_id')[1].split('def _stored_fields')[0]
    assert 'len(tokens) == 1' in seller
    assert 'return tokens[0]' in seller
    assert '_choose_seller_tax_id' in seller
    asked = _TICKET.split('def _choose_seller_tax_id')[1].split('def _our_tax_id')[0]
    assert '_ask_decision(' in asked
    assert 'len(by_path) < 2' in asked
    assert "criteria['none']" in asked
    assert 'decision_min_confidence' in asked
    shown = _TICKET.split('def _vat_for_ticket')[1].split('def _document_vals')[0]
    assert 'return body, seller, company_vat' in shown
    assert "body.get('nif')" in shown
    vendor = _TICKET.split('def _vendor_by_vat')[1].split('def _fill_vendor')[0]
    assert 'self.issuer_vat' in vendor
    assert 'seller == company_vat' in vendor


def test_our_id_leaves_the_issuer_slot_whatever_the_paper_called_it():
    shown, company = without_company_tax_id({
        'emisor': 'Hoteles Ejemplo de España, S.A.',
        'nif': 'B12345674',
        'establecimiento': 'Hotel Ejemplo Centro',
    }, 'B12345674')
    assert company == 'B12345674'
    assert 'nif' not in shown
    assert shown['emisor'].startswith('Hoteles')
    assert shown['establecimiento'] == 'Hotel Ejemplo Centro'
    kept, company = without_company_tax_id({
        'nif': 'A11223344',
    }, 'B12345674')
    assert kept['nif'] == 'A11223344'
    assert company == ''


def test_a_card_slip_has_no_tax_id_inside_its_codes():
    slip = {
        'banco': 'Banco Ejemplo Pagos',
        'emisor': 'Cafe Ejemplo',
        'aid': 'A0000000031010',
        'tpv': '01234567',
        'tarjeta': 'Visa Credit ************0000',
    }
    assert tax_candidates(slip, 'B12345674') == []
    shown = reading_for_phone(slip, 'B12345674', '')
    assert 'issuer_vat' not in shown
    assert 'company_vat' not in shown
    assert tax_tokens('CIF: B-12.345.674') == ['B12345674']
    assert tax_tokens('NIF ES B12345674, Villaejemplo') == ['B12345674']


def test_our_id_is_not_shown_when_the_paper_does_not_print_it():
    shown = reading_for_phone({
        'emisor': 'Bar Manolo',
        'nif': 'A11223344',
    }, 'B12345674', 'A11223344')
    assert 'company_vat' not in shown
    assert shown['issuer_vat'] == 'A11223344'


def test_the_hotel_id_stays_when_ours_was_in_the_other_slot():
    shown = reading_for_phone({
        'emisor': 'Hoteles Ejemplo de España, S.A.',
        'nif': 'B12345674',
        'cif_emisor': 'A11223344',
        'establecimiento': 'Hotel Ejemplo Centro',
    }, 'B12345674', 'A11223344')
    assert shown['company_vat'] == 'B12345674'
    assert shown['issuer_vat'] == 'A11223344'
    assert 'nif' not in shown
    assert 'cif_emisor' not in shown
    assert shown['establecimiento'] == 'Hotel Ejemplo Centro'
