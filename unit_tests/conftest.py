# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""Pytest: the pure helpers this module reads from Secretary and pns_base, under Odoo's names."""
import importlib.util
import sys
import types
from pathlib import Path

import pytest

_MODULES = Path(__file__).resolve().parents[2]
_CAPTURE_READ = _MODULES / 'pns_secretary' / 'common' / 'utils' / 'capture_read.py'
_CAPTURE_READ_NAME = 'odoo.addons.pns_secretary.utils.capture_read'
_PDF_IO = _MODULES / 'pns_base' / 'stacks' / 'owl2' / 'pns_base' / 'utils' / 'pdf_io.py'
_PDF_IO_NAME = 'odoo.addons.pns_base.utils.pdf_io'


def _load(name, path):
    for parent in ('odoo', 'odoo.addons', name.rsplit('.', 2)[0], name.rsplit('.', 1)[0]):
        sys.modules.setdefault(parent, types.ModuleType(parent))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules[name] = module
    return module


# Secretary is its own repo, next to this one; the ticket utils import its reader.
if _CAPTURE_READ_NAME not in sys.modules and _CAPTURE_READ.exists():
    _load(_CAPTURE_READ_NAME, _CAPTURE_READ)


@pytest.fixture
def pns_base_pdf_io(monkeypatch):
    """pns_base's ``pdf_io`` under the name Odoo gives it, for this test only."""
    if not _PDF_IO.exists():
        pytest.skip('pns_base is not next to this repo')
    for name in ('odoo', 'odoo.addons', 'odoo.addons.pns_base', 'odoo.addons.pns_base.utils'):
        if name not in sys.modules:
            monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    spec = importlib.util.spec_from_file_location(_PDF_IO_NAME, _PDF_IO)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setitem(sys.modules, _PDF_IO_NAME, module)
    return module
