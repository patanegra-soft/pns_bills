# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""Odoo 20: attachments have no ``datas`` and a Binary field reads as a BinaryValue."""
import ast
import base64
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_TICKET = (_ROOT / 'common' / 'models' / 'bill_ticket.py').read_text(encoding='utf-8')


def _function(name):
    tree = ast.parse(_TICKET)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    space = {'base64': base64}
    exec(compile(ast.Module(body=[node], type_ignores=[]), 'bill_ticket.py', 'exec'), space)
    return space[name]


class BinaryValue:
    """Odoo 20 shape: a buffer over the decoded content."""

    def __init__(self, content):
        self.content = content

    def __bool__(self):
        return bool(self.content)

    def __bytes__(self):
        return self.content


def test_attachments_go_through_raw():
    for path in (_ROOT / 'common').rglob('*.py'):
        text = path.read_text(encoding='utf-8')
        assert '.datas' not in text and "'datas':" not in text, path.name
    assert "bytes(att.raw or b'')" in _TICKET
    assert 'check_access_rights' not in _TICKET


def test_a_picture_reads_the_same_on_every_series():
    image_b64 = _function('_image_b64')
    photo = b'\xff\xd8\xff\xe0 invented jpeg'
    coded = base64.b64encode(photo).decode()
    assert image_b64(coded) == coded
    assert image_b64(coded.encode()) == coded
    assert image_b64(BinaryValue(photo)) == coded
    assert image_b64(BinaryValue(b'')) is False
    assert image_b64(False) is False


def test_the_text_pdf_is_written_as_text():
    """Odoo 20 refuses bytes on a Binary field other than ``raw``."""
    assert _TICKET.split('def _pdf_b64(', 1)[1].split('\nclass ', 1)[0].rstrip().endswith(
        'return base64.b64encode(out).decode()'
    )
