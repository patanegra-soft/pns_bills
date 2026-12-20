# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""A billable: a ticket, a receipt or a bill someone handed in, waiting for the accountant.

One row per distinct document. The phone does not know this model: it is
Secretary's ``tickets`` capture kind. A second send of the same id rewrites
that row. A billed row stays.
"""
import base64
import hashlib
import json
import logging
import re
import threading
import unicodedata
from datetime import datetime

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools.mimetypes import guess_mimetype
from odoo.addons.pns_ai_mcp.utils.domain_index import CHOICE_CARDINALITY
from odoo.addons.pns_base.utils.compat import check_access

from odoo.addons.pns_secretary.utils.auth import require_same_user
from odoo.addons.pns_secretary.utils.capture_read import month_words, printed_day, shrink_photo_bytes
from odoo.addons.pns_secretary.utils.secretary_identity import SECRETARY_AGENT_CODE

from ..utils.tax_id import seller_candidates, tax_candidates
from ..utils.ticket_read import SCAN_CONTEXT_CODE, closest_percent, ticket_amounts

_logger = logging.getLogger(__name__)

_SELLER_CHOICE = (
    "Which field is the tax id of the establishment that issued the ticket, "
    "the seller, not the customer? Pick none if you cannot tell."
)
_SELLER_NONE = "None of these fields is the establishment's tax id."
# «none» takes the last option.
_CHOICE_CAP = CHOICE_CARDINALITY - 1
# What the paper puts on a billable. Someone may correct each of them by hand.
_PAPER = (
    'kind', 'subkind', 'issuer_name', 'ticket_number', 'ticket_date', 'ticket_time', 'voice_note',
    'issuer_vat', 'company_vat', 'amount_untaxed', 'amount_tax', 'amount_total',
)
# What moves the ticket's row in Scans: its reading, its files, its bill.
_SCAN_WITNESSED = frozenset(('document_json', 'move_id'))


def _vat_key(value):
    raw = re.sub(r'[^0-9A-Za-z]', '', str(value or '')).upper()
    if raw.startswith('ES') and len(raw) > 2:
        return raw[2:]
    return raw


def _face_text(value):
    """A read value as the phone prints it. Nothing is empty."""
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _amount_bit(value):
    """The total as digits and a dot. Empty when there is none."""
    if value is None or value == '':
        return ''
    return re.sub(r'[^0-9.]+', '', _face_text(value).strip().replace(',', '.', 1))


def _vat_digits(value):
    """Digits only. Catalog rows often keep hyphens the ticket key drops."""
    return re.sub(r'\D', '', _vat_key(value))


def _partners_by_vat(Partner, vat):
    """Partners whose tax ID matches after stripping punctuation and ES.

    ``vat ilike B98765432`` misses a catalog row stored as ``B-98765432``.
    Search by the digit core, then keep only exact key matches.
    """
    key = _vat_key(vat)
    if not key:
        return Partner.browse()
    digits = _vat_digits(key)
    needle = digits if len(digits) >= 7 else key
    return Partner.search([('vat', 'ilike', needle)]).filtered(
        lambda partner: _vat_key(partner.vat) == key,
    )


def _money(value):
    if isinstance(value, bool) or value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(' ', '').replace('€', '')
    if ',' in text and '.' in text:
        text = text.replace('.', '').replace(',', '.')
    elif ',' in text:
        text = text.replace(',', '.')
    try:
        return float(text)
    except ValueError:
        return 0.0


def _amount_printed(ticket):
    """Did the paper print an amount at all? Zero is an amount: a first
    month waived on a subscription is still a bill. Nothing is not."""
    fields_ = ticket.get('fields') if isinstance(ticket.get('fields'), dict) else {}
    return any(
        fields_.get(key) not in (None, '', False)
        for key in ('total', 'importe', 'base')
    )


def _body(ticket):
    """The reading, not who sent it. The photo hash is added by the fingerprint.

    A card slip often has comercio / importe and no base or IVA. Missing
    tax is zero. Missing base with a total uses that total as the line.
    Missing total with a base and a tax is the base plus the tax.
    """
    fields_ = ticket.get('fields') if isinstance(ticket.get('fields'), dict) else {}
    lineas = fields_.get('lineas') if isinstance(fields_.get('lineas'), list) else []
    emisor = str(
        fields_.get('emisor') or fields_.get('comercio') or ''
    ).strip()
    fecha = str(fields_.get('fecha') or '').strip()
    total = fields_.get('total')
    if total in (None, '') and fields_.get('importe') not in (None, ''):
        total = fields_.get('importe')
    base = _money(fields_.get('base'))
    iva = _money(fields_.get('iva'))
    printed = None if total in (None, '') else _money(total)
    base, iva, total_m = ticket_amounts(base, iva, printed)
    return {
        'kind': ticket.get('kind') or '',
        'fecha': fecha,
        'hora': fields_.get('hora') or '',
        'emisor': emisor,
        'nif': _vat_key(
            fields_.get('vat') or fields_.get('nif') or fields_.get('cif')
        ),
        'base': base,
        'iva': iva,
        'total': total_m,
        'lineas': lineas,
    }


def _photo_mark(image):
    """Hash of the picture bytes. Two shots are not the same ticket."""
    coded = _image_b64(image)
    if not coded:
        return ''
    try:
        raw = base64.b64decode(coded)
    except Exception:
        raw = coded.encode('utf-8')
    if not raw:
        return ''
    return hashlib.sha256(raw).hexdigest()


def _kept_fields(fields):
    """Every value the phone can change. Empty ones do not count."""
    if not isinstance(fields, dict):
        return {}
    out = {}
    for key, value in fields.items():
        if value in (None, '', [], {}):
            continue
        out[str(key)] = value
    return out


def _interactive(ticket):
    """Kind, the whole reading (the voice note included) and the photo.

    The assigned id and the billed state are not part of this.
    """
    fields_ = ticket.get('fields') if isinstance(ticket.get('fields'), dict) else {}
    fields_ = dict(fields_)
    note = str(fields_.get('nota') or ticket.get('note') or '').strip()
    if note:
        fields_['nota'] = note
    else:
        fields_.pop('nota', None)
    return {
        'kind': ticket.get('kind') or '',
        'fields': _kept_fields(fields_),
        'photo': _photo_mark(ticket.get('image')),
    }


def _as_ticket(pay):
    """A linked slip, in the same shape as the expense."""
    if not pay:
        return None
    if isinstance(pay, dict):
        return pay
    try:
        fields_ = json.loads(getattr(pay, 'fields_json', None) or '{}')
    except (ValueError, TypeError):
        fields_ = {}
    if not isinstance(fields_, dict):
        fields_ = {}
    else:
        fields_ = dict(fields_)
    note = str(getattr(pay, 'note', None) or '').strip()
    if note:
        fields_['nota'] = note
    return {
        'kind': getattr(pay, 'kind', None) or '',
        'fields': fields_,
        'image': getattr(pay, 'image', None),
        'id': getattr(pay, 'id', 0) or 0,
    }


def _fingerprint(ticket, pay=None):
    """What makes the Odoo button blink, for this one row.

    Data, photo, voice note and whether it is linked to another row
    (and that row's own data and photo). Not the assigned id, not
    whether a bill already exists. The same hash skips the rewrite.
    """
    body = _interactive(ticket)
    other = _as_ticket(pay)
    if other:
        try:
            body['link'] = int(other.get('id') or other.get('line_id') or 0)
        except (TypeError, ValueError):
            body['link'] = 0
        body['linked'] = _interactive(other)
    else:
        body['link'] = 0
        body['linked'] = {}
    raw = json.dumps(body, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _plain(body):
    lines = [
        body.get('kind') or '',
        body.get('fecha') or '',
        body.get('hora') or '',
        body.get('emisor') or '',
        body.get('nif') or '',
        str(body.get('base') or ''),
        str(body.get('iva') or ''),
        str(body.get('total') or ''),
    ]
    for line in body.get('lineas') or []:
        if isinstance(line, dict):
            lines.append(' '.join(
                str(line.get(key) or '') for key in ('cantidad', 'texto', 'importe')
            ).strip())
    return '\n'.join(bit for bit in lines if bit)


def _image_b64(raw):
    if raw is not None and not isinstance(raw, (bytes, str)):
        # Odoo 20 reads a Binary field as a BinaryValue over the bytes.
        raw = base64.b64encode(bytes(raw)).decode() if raw else False
    if isinstance(raw, bytes):
        try:
            raw = raw.decode()
        except UnicodeDecodeError:
            return False
    if not raw or not isinstance(raw, str):
        return False
    if ',' in raw:
        raw = raw.split(',', 1)[1]
    raw = raw.strip()
    return raw or False


def _shrink_stored_image(raw):
    """The same photo, small, keeping a data-url prefix when it had one."""
    if isinstance(raw, bytes):
        try:
            raw = raw.decode()
        except UnicodeDecodeError:
            return raw
    if not isinstance(raw, str) or not raw.strip():
        return raw
    prefix = ''
    body = raw
    if raw.strip().startswith('data:') and ',' in raw:
        prefix, body = raw.split(',', 1)
        prefix += ','
    try:
        blob = base64.b64decode(body)
    except Exception:
        return raw
    small = shrink_photo_bytes(blob)
    if small == blob:
        return raw
    return prefix + base64.b64encode(small).decode()


def _file_bit(value):
    """The same short token the phone puts in a shared file name."""
    text = unicodedata.normalize('NFD', str(value or ''))
    text = ''.join(
        char for char in text if unicodedata.category(char) != 'Mn'
    )
    text = re.sub(r'[^A-Za-z0-9.]+', '', text)
    return (text[:40] or 'nd')


def _reading_text(kind, facts):
    """The share JSON of one reading, one fact per line. Empty when nothing was read."""
    if not facts:
        return False
    out = {'kind': kind} if kind else {}
    out.update(facts)
    return json.dumps(out, ensure_ascii=False, indent=2)


def _share_fields(ticket):
    try:
        stored = json.loads(ticket.document_json or '{}')
    except (ValueError, TypeError):
        stored = {}
    if not isinstance(stored, dict):
        stored = {}
    fields = stored.get('fields') if isinstance(stored.get('fields'), dict) else {}
    kind = stored.get('kind') or ticket.kind or ''
    return kind, fields


def _share_stem(ticket, who):
    """``fecha.hora_ticket_kind_who_amount``, as the phone names a share."""
    kind, fields = _share_fields(ticket)
    fecha = _file_bit(fields.get('fecha')) if fields.get('fecha') else ''
    hora = _file_bit(fields.get('hora')) if fields.get('hora') else ''
    if fecha == 'nd':
        fecha = ''
    if hora == 'nd':
        hora = ''
    if fecha and hora:
        stamp = fecha + '.' + hora
    else:
        stamp = fecha or hora
    head = (stamp + '_ticket') if stamp else 'ticket'
    mid = ('_' + kind) if kind else ''
    amount = re.sub(
        r'[^0-9.]+', '', str(fields.get('total') or '').replace(',', '.'),
    )
    return head + mid + '_' + _file_bit(who) + '_' + (amount or 'nd')


def _jpeg_bytes(raw):
    if isinstance(raw, bytes):
        try:
            raw = raw.decode()
        except UnicodeDecodeError:
            return raw
    coded = _image_b64(raw)
    if not coded:
        return b''
    try:
        return base64.b64decode(coded)
    except Exception:
        return b''


def _zip_name(tickets, who, when):
    """The name the phone gives the zip of this same pile."""
    stamp = when.strftime('%Y%m%d.%H%M')
    total = 0.0
    any_amount = False
    for ticket in tickets:
        _kind, fields = _share_fields(ticket)
        text = re.sub(
            r'[^0-9.]+', '', str(fields.get('total') or '').replace(',', '.'),
        )
        if not text or text == '.':
            continue
        try:
            total += float(text)
        except ValueError:
            continue
        any_amount = True
    if any_amount:
        label = ('%.2f' % (round(total * 100) / 100.0)).rstrip('0').rstrip('.')
    else:
        label = 'nd'
    return '%s_tickets_%s_%s_%s.zip' % (
        stamp, len(tickets), _file_bit(who), label or 'nd',
    )


def _pdf_b64(text):
    lines = []
    for line in (text or '').splitlines() or [' ']:
        line = line.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
        try:
            line.encode('latin-1')
        except UnicodeEncodeError:
            line = line.encode('latin-1', 'replace').decode('latin-1')
        lines.append(line[:110])
    y = 800
    parts = ['BT', '/F1 11 Tf']
    for line in lines[:50]:
        parts.append('1 0 0 1 40 %s Tm (%s) Tj' % (y, line))
        y -= 14
    parts.append('ET')
    stream = '\n'.join(parts).encode('latin-1', 'replace')
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
        b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ]
    out = bytearray(b'%PDF-1.4\n')
    xref = [0]
    for index, body in enumerate(objects, start=1):
        xref.append(len(out))
        out += b'%d 0 obj\n' % index + body + b'\nendobj\n'
    start = len(out)
    out += b'xref\n0 %d\n' % (len(objects) + 1)
    out += b'0000000000 65535 f \n'
    for pos in xref[1:]:
        out += b'%010d 00000 n \n' % pos
    out += b'trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF' % (
        len(objects) + 1, start,
    )
    return base64.b64encode(out).decode()


class BillTicket(models.Model):
    _name = 'bill.ticket'
    _description = 'Billable ticket'
    _inherit = ['mail.thread', 'secretary.capture.mixin', 'scan.kind.mixin']
    _order = 'is_billed, sent_at desc, id desc'

    _scan_manager_group = 'account.group_account_manager'
    _secretary_capture_code = 'tickets'
    _secretary_capture_context = SCAN_CONTEXT_CODE
    _secretary_capture_sequence = 10

    def _auto_init(self):
        """The column ``concept`` is now ``kind``: its values move before the ORM adds it.

        Here and not in ``migrations/``: Odoo 14 does not run those.
        """
        cr = self.env.cr
        cr.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = %s AND column_name IN ('concept', 'kind')",
            (self._table,),
        )
        found = {row[0] for row in cr.fetchall()}
        if found == {'concept'}:
            cr.execute('ALTER TABLE "%s" RENAME COLUMN concept TO kind' % self._table)
        elif found == {'concept', 'kind'}:
            cr.execute(
                'UPDATE "%s" SET kind = concept '
                "WHERE (kind IS NULL OR kind = '') AND concept IS NOT NULL" % self._table
            )
            cr.execute('ALTER TABLE "%s" DROP COLUMN concept' % self._table)
        return super()._auto_init()

    # ── Capture kind: the ticket pile ────────────────────────────────────

    @api.model
    def _capture_offered(self, user):
        return self._offered_on_phone(user)

    @api.model
    def _capture_card(self):
        return {
            'code': 'tickets',
            'label': _('Tickets'),
            'kind': _('Kind'),
            'columns': [
                {'key': 'subkind', 'label': _('Subkind')},
                {'key': 'fecha', 'label': _('Date')},
                {'key': 'hora', 'label': _('Time')},
                {'key': 'emisor', 'label': _('Issuer')},
                {'key': 'total', 'label': _('Total')},
                {'key': 'tarjeta', 'label': _('Card')},
                {'key': 'place', 'label': _('Location')},
            ],
            'ready': _('Tickets are ready.'),
            'share': {'name': 'tickets'},
            'link': {
                'drag': _('Drag onto its ticket'),
                'pick': _('Select payments and press Unlink again.'),
                'ask': _('Unlink the marked payments?'),
                'amount': _('The amounts do not match.'),
            },
            'locked': _('This ticket is already billed.'),
        }

    @api.model
    def _capture_message(self):
        """The context body, then the kinds the code files by. Empty when the context is off."""
        if 'ai.context' not in self.env:
            return ''
        from ..utils.ticket_read import scan_instruction

        ctx = self.env['ai.context'].sudo().search([
            ('code', '=', SCAN_CONTEXT_CODE), ('active', '=', True),
        ], limit=1)
        return scan_instruction(
            ctx.content or '', self._subkinds_in_use(), self._subkind_language(),
        )

    @api.model
    def _subkinds_in_use(self):
        """``{kind: [subkind, …]}`` as the latest tickets write them.

        A subkind can be typed by hand and lands in the reader's text, so
        only short one-line names go, and a few per kind.
        """
        used = {}
        rows = self.sudo().search_read(
            [('subkind', '!=', False), ('kind', '!=', False)],
            ['kind', 'subkind'], order='id desc', limit=2000,
        )
        for row in rows:
            name = ' '.join(row['subkind'].split())
            kind = ' '.join(row['kind'].split())
            if not name or len(name) > 40 or len(kind) > 40:
                continue
            names = used.setdefault(kind, [])
            if name not in names and len(names) < 12:
                names.append(name)
        return used

    @api.model
    def _subkind_language(self):
        """The company's language, by name: the books are the company's."""
        code = self.env.company.partner_id.lang or self.env.user.lang or ''
        lang = self.env['res.lang'].sudo().search([('code', '=', code)], limit=1) if code else None
        return lang.name if lang else code

    @api.model
    def _capture_save(self, line, content):
        """One photo may hold several sheets: a card slip can pair with its expense."""
        from ..utils.ticket_read import peel_ticket_readings

        line.batch_id._capture_sheets(line, peel_ticket_readings(content or ''))

    @api.model
    def _capture_unfinished(self, content):
        from ..utils.ticket_read import unfinished_object

        return unfinished_object(content)

    @api.model
    def _capture_account(self, line):
        if line.kind == 'pago' and line.pay_for_id:
            expense = line.pay_for_id
        else:
            expense = line
        bill = self.sudo()._billable_of(expense)
        return bill._account_state() if bill else 'open'

    @api.model
    def _capture_sheet_vals(self, source):
        return {'pay_for_id': False, 'pay_held': bool(source.pay_held)}

    @api.model
    def _capture_requeue(self, line, reread):
        # A reread does not pair again. A new photo still can.
        if reread:
            self._drop_pay_links(line)
        return {'pay_for_id': False, 'pay_held': bool(reread)}

    @api.model
    def _capture_pinned(self, line):
        """An open facturable receives the late pin if it had none."""
        rec = self.sudo()._billable_of(line)
        if rec and rec._account_state() == 'open':
            rec._copy_last_place(line.batch_id)

    @api.model
    def _capture_refresh(self, batch):
        try:
            self._offer_pairs(batch)
        except Exception:
            _logger.exception('pns_bills: offering pairs on batch %s failed', batch.id)
        self._restack_pairs(batch)

    @api.model
    def _capture_fields(self, line, fields):
        """The establishment's tax id and ours, apart, as the phone shows them."""
        from ..utils.tax_id import reading_for_phone

        ours = getattr(self.env.company, 'vat', None) or ''
        return reading_for_phone(fields, ours, self._seller_tax_id(fields, ours))

    @api.model
    def _capture_row(self, line, fields):
        who = fields.get('emisor') or ''
        if line.kind == 'pago':
            who = fields.get('comercio') or fields.get('banco') or who
        return {
            'link_to': line.pay_for_id.id or 0,
            'link_away': self._pair_away(line),
            'drag': line.kind == 'pago',
            'cells': {
                'subkind': _face_text(fields.get('subkind')),
                'fecha': _face_text(fields.get('fecha')),
                'hora': _face_text(fields.get('hora')),
                'emisor': _face_text(who),
                'total': _face_text(fields.get('total')),
                'tarjeta': re.sub(r'^[\s*]+', '', _face_text(fields.get('tarjeta'))),
            },
            'face': self._phone_face(line.kind or '', fields) if fields else [],
            'share': self._phone_share(line.kind or '', fields) if fields else None,
        }

    @api.model
    def _phone_share(self, kind, fields):
        """What Share puts in the zip: the file name, the amount, the text and the lines table."""
        stamp = '.'.join(
            bit for bit in (_file_bit(fields.get('fecha')), _file_bit(fields.get('hora'))) if bit
        )
        name = (stamp + '_ticket' if stamp else 'ticket') + ('_' + kind if kind else '')
        lines = [kind] if kind else []
        seen = {'lineas'}

        def push(key, value):
            if value is None or value == '':
                return
            if isinstance(value, (dict, list)):
                text = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
            else:
                text = _face_text(value)
            lines.append('%s: %s' % (key, text))

        for key in ('fecha', 'hora', 'emisor', 'nif', 'base', 'iva', 'total', 'nota'):
            seen.add(key)
            if key in fields:
                push(key, fields[key])
        for key, value in fields.items():
            if key not in seen:
                seen.add(key)
                push(key, value)
        out = {'name': name, 'amount': _amount_bit(fields.get('total')), 'text': lines}
        items = [item for item in (fields.get('lineas') or []) if isinstance(item, dict)] \
            if isinstance(fields.get('lineas'), list) else []
        if items:
            head = ['cantidad', 'texto', 'importe']
            for item in items:
                head.extend(key for key in item if key not in head)
            out['table'] = {
                'head': head,
                'numeric': [key in ('cantidad', 'importe') for key in head],
                'rows': [[_face_text(item.get(key)) for key in head] for item in items],
            }
        return out

    @api.model
    def _phone_face(self, kind, fields):
        """The opened row: who, when, amount and payment, then the rest, then the lines."""
        blocks = []
        if kind:
            blocks.append({'title': kind})
        used = {'lineas', 'subkind'}
        if fields.get('subkind'):
            blocks.append({'label': _('Subkind'), 'text': _face_text(fields['subkind'])})
        blocks.append({'place': _('Location')})
        if fields.get('nota'):
            used.add('nota')
            blocks.append({'label': _('Note'), 'text': _face_text(fields['nota'])})
        if fields.get('company_vat'):
            used.add('company_vat')
            blocks.append({'label': _('Our VAT'), 'text': _face_text(fields['company_vat'])})
        groups = (
            (_('Who'), (
                ('emisor', 'emisor'),
                ('issuer_vat', _('Establishment VAT')),
                ('nif', 'nif'),
            )),
            (_('When'), (('fecha', 'fecha'), ('hora', 'hora'))),
            (_('Amount'), (('base', 'base'), ('iva', 'iva'), ('total', 'total'))),
            (_('Payment'), (
                ('banco', _('Bank')),
                ('tarjeta', _('Card')),
                ('medio', _('How paid')),
                ('debito_credito', _('How paid')),
                ('comercio', _('Merchant')),
                ('sn', _('Serial')),
                ('tvp', _('TPV')),
            )),
        )
        for title, specs in groups:
            rows = []
            for key, label in specs:
                used.add(key)
                value = fields.get(key)
                if value is not None and value != '':
                    rows.append({'label': label, 'text': _face_text(value)})
            if rows:
                blocks.append({'title': title, 'rows': rows})
        for key, value in fields.items():
            if key in used or value is None or value == '' or isinstance(value, (dict, list)):
                continue
            blocks.append({'label': key, 'text': _face_text(value)})
        items = fields.get('lineas')
        if isinstance(items, list):
            rows = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                row = [
                    _face_text(item.get('cantidad')),
                    _face_text(item.get('texto')),
                    _face_text(item.get('importe')),
                ]
                if any(row):
                    rows.append(row)
            if rows:
                blocks.append({'title': _('Lines'), 'lines': rows})
        return blocks

    @api.model
    def _capture_link(self, batch, line_id, target_id):
        """A card-terminal slip dropped onto the expense it pays."""
        pay = self._link_pay(batch, line_id, target_id)
        if pay:
            return pay, ''
        return pay, self._link_error(batch, line_id, target_id)

    @api.model
    def _capture_unlink(self, batch, line_id):
        pay = self._unlink_pay(batch, line_id)
        if pay:
            return pay, ''
        line = batch._line_of(line_id)
        return pay, 'posted' if line and line._billed() else 'unknown_line'

    @api.model
    def _capture_sendable(self, lines):
        """Every expense, and every slip that pays nothing yet.

        A slip on its expense travels with it. A row not read yet goes
        only when it already has a facturable, which then waits.
        """
        out = lines.browse()
        for line in lines:
            if line.kind == 'pago':
                if line.pay_for_id or line.pay_held or line.state != 'done':
                    continue
            elif not line._reading() and not line.track_id and not (line.note or '').strip():
                continue
            out |= line
        return out

    @api.model
    def _capture_deliver(self, batch, lines):
        """Store or update the facturables of these rows. The rest of the card's go."""
        self = self.sudo()
        tickets = []
        for line in lines.sorted('sequence'):
            fields = self._capture_fields(line, line._reading())
            said = (line.note or '').strip()
            if said:
                fields['nota'] = said
            row = {
                'kind': line.kind or '',
                'fields': fields,
                'line_id': line.id,
                'track_id': line.track_id or '',
                'batch_id': batch.id,
            }
            if line.image:
                row['image'] = line.image
            if not fields:
                row['hold'] = True
            if line.kind != 'pago':
                pay = batch.line_ids.filtered(
                    lambda item, want=line.id: item.kind == 'pago' and item.pay_for_id.id == want
                )[:1]
                self._adopt_pay(batch, line, pay.id or 0)
            tickets.append(row)
        result = self._take_tickets(batch.user_id, tickets, batch.id)
        self._apply_batch_pays(batch)
        tracks = []
        for row in (result or {}).get('lines') or []:
            if not row.get('track_id'):
                continue
            try:
                line_id = int(row.get('line_id') or 0)
            except (TypeError, ValueError):
                continue
            line = batch.line_ids.filtered(lambda item, want=line_id: item.id == want)[:1]
            fresh = int(row['track_id'])
            if line and line.track_id != fresh:
                line.sudo().write({'track_id': fresh})
            tracks.append({'line_id': line_id, 'track_id': fresh})
        return {'tracks': tracks}

    # ── The pile: a slip and the expense it pays ─────────────────────────

    @api.model
    def _offer_pairs(self, batch):
        """Link the one pair on this card. The rule lives in pay_link."""
        from ..utils.pay_link import chosen_links, pay_minutes

        rows = []
        taken = set()
        for line in batch.line_ids:
            if line.kind == 'pago' and line.pay_for_id:
                taken.add(line.pay_for_id.id)
        for line in batch.line_ids:
            if line._billed() or line.state != 'done' or not line.kind:
                continue
            if line.kind == 'pago':
                if line.pay_for_id or line.pay_held:
                    continue
            elif line.id in taken or self._pair_away(line):
                continue
            fields = line._reading()
            pin = line.capture_ll()
            if pin:
                fields['lat'], fields['lng'] = pin
            fields['scan_day'] = line._scan_day()
            rows.append({'id': line.id, 'kind': line.kind, 'fields': fields})
        Ticket = self.sudo()
        for pay_id, ticket_id in chosen_links(
            rows, Ticket._places_match, Ticket._month_words(), pay_minutes(self.env),
        ):
            self._link_pay(batch, pay_id, ticket_id)

    @api.model
    def _restack_pairs(self, batch):
        """A slip that already points at an expense sits on the line under it."""
        for pay in batch.line_ids.filtered(lambda row: row.kind == 'pago' and row.pay_for_id):
            ticket = pay.pay_for_id
            if not ticket or ticket.batch_id.id != batch.id:
                continue
            if pay.sequence == (ticket.sequence or 0) + 1:
                continue
            self._seat_pay(batch, pay, ticket)

    @api.model
    def _seat_pay(self, batch, pay, ticket):
        """The slip takes the line just under its expense."""
        want = (ticket.sequence or 0) + 1
        later = batch.line_ids.filtered(
            lambda row: row.id not in (pay.id, ticket.id)
            and (row.sequence or 0) >= want
        )
        for row in later:
            row.sudo().write({'sequence': (row.sequence or 0) + 1})
        pay.sudo().write({
            'sequence': want,
            'pay_for_id': ticket.id,
            'pay_held': False,
        })

    @api.model
    def _ticket_line(self, batch, ticket_id):
        """The expense row, on this pile or another pile of the same user."""
        Line = self.env['secretary.scan.batch.line']
        here = batch._line_of(ticket_id)
        if here:
            return here
        try:
            want = int(ticket_id or 0)
        except (TypeError, ValueError):
            return Line
        if not want:
            return Line
        ticket = Line.sudo().browse(want).exists()
        if not ticket or ticket.batch_id.user_id != batch.user_id:
            return Line
        ticket.batch_id._require_owner()
        return ticket

    @api.model
    def _link_pay(self, batch, pay_id, ticket_id):
        """Drop a slip onto its expense. The slip is the one that moves."""
        batch._require_owner()
        Line = self.env['secretary.scan.batch.line']
        pay = batch._line_of(pay_id)
        ticket = self._ticket_line(batch, ticket_id)
        if not pay or not ticket or pay.id == ticket.id or pay._billed() or ticket._billed():
            return Line
        if pay.kind != 'pago' or not ticket.kind or ticket.kind == 'pago':
            return Line
        from ..utils.pay_link import same_total
        if not same_total(pay._reading(), ticket._reading()):
            return Line
        others = Line.sudo().search([
            ('pay_for_id', '=', ticket.id),
            ('id', '!=', pay.id),
            ('batch_id.user_id', '=', batch.user_id.id),
        ])
        if others:
            others.sudo().write({'pay_for_id': False, 'pay_held': True})
        home = ticket.batch_id
        if pay.batch_id != home:
            pay.sudo().write({'batch_id': home.id})
        self._seat_pay(home, pay, ticket)
        return pay

    @api.model
    def _link_error(self, batch, pay_id, ticket_id):
        """Why a drop did not seat. A billed row is posted. A different total is amount."""
        pay = batch._line_of(pay_id)
        ticket = self._ticket_line(batch, ticket_id)
        if any(row and row._billed() for row in (pay, ticket)):
            return 'posted'
        if not pay or not ticket or pay.id == ticket.id:
            return 'unknown_line'
        if pay.kind != 'pago' or not ticket.kind or ticket.kind == 'pago':
            return 'unknown_line'
        from ..utils.pay_link import same_total
        if not same_total(pay._reading(), ticket._reading()):
            return 'amount'
        return 'unknown_line'

    @api.model
    def _unlink_pay(self, batch, pay_id):
        """Take the link off. The same reading does not put it back."""
        batch._require_owner()
        pay = batch._line_of(pay_id)
        if not pay or pay.kind != 'pago' or pay._billed():
            return self.env['secretary.scan.batch.line']
        pay.sudo().write({'pay_for_id': False, 'pay_held': True})
        return pay

    @api.model
    def _adopt_pay(self, batch, expense, pay_line_id):
        """Which slip pays this expense. Zero means none.

        A posted bill is left alone inside the ticket update. The pile
        still records the choice.
        """
        batch._require_owner()
        if not expense or expense._billed():
            return
        try:
            want = int(pay_line_id or 0)
        except (TypeError, ValueError):
            want = 0
        if not want:
            current = batch.line_ids.filtered(
                lambda row: row.pay_for_id.id == expense.id and row.kind == 'pago'
            )
            for pay in current:
                self._unlink_pay(batch, pay.id)
            self.sudo()._apply_pay(expense)
            return
        linked = batch._line_of(want)
        if not (linked and linked.pay_for_id.id == expense.id):
            self._link_pay(batch, want, expense.id)
        self.sudo()._apply_pay(expense)

    @api.model
    def _drop_pay_links(self, line):
        """A reread drops this photo's payment links.

        The link is not put back: ``pay_held`` stops the next refresh from
        gluing the same rows. Linking again is Link payments.
        """
        owner = line.batch_id.user_id.id
        Line = self.env['secretary.scan.batch.line'].sudo()
        was = line.pay_for_id
        pointed = Line.search([
            ('pay_for_id', '=', line.id),
            ('batch_id.user_id', '=', owner),
        ])
        pointed.write({'pay_for_id': False, 'pay_held': True})
        line.sudo().write({'pay_for_id': False, 'pay_held': True})
        Ticket = self.sudo()
        rec = Ticket._billable_of(line)
        if rec and rec.has_payment:
            Ticket._apply_pay(line, rec=rec)
        if was:
            owe = Ticket._billable_of(was)
            if owe and owe.has_payment and (not rec or owe.id != rec.id):
                Ticket._apply_pay(was, rec=owe)

    @api.model
    def _pair_away(self, line):
        """The number of this row's pair when it sits in another pile. 0 if none.

        Facturables can link a slip and a ticket scanned in different piles.
        """
        if line.kind == 'pago':
            other = line.pay_for_id
            if other and other.batch_id != line.batch_id:
                return other.scan_no or other.id
            return 0
        if not line.kind:
            return 0
        other = line.sudo().search([
            ('pay_for_id', '=', line.id),
            ('kind', '=', 'pago'),
            ('batch_id', '!=', line.batch_id.id),
            ('batch_id.user_id', '=', line.batch_id.user_id.id),
        ], limit=1)
        return (other.scan_no or other.id) if other else 0

    sent_at = fields.Datetime(string='Sent at', required=True, default=fields.Datetime.now)
    sender_id = fields.Many2one('res.users', string='Sent by', required=True)
    spender_id = fields.Many2one(
        'res.users', string='Spent by', required=True,
        help='Who paid. Starts as the person who sent the file.',
    )
    kind = fields.Char(string='Kind')
    subkind = fields.Char(
        string='Subkind',
        help='What was bought within the kind, when the ticket makes it plain '
             '(for fuel: diesel or petrol). Empty when it does not.',
    )
    issuer_name = fields.Char(string='Name on the ticket')
    vendor_match_ids = fields.Many2many(
        'res.partner',
        compute='_compute_vendor_match_ids',
        string='Matching vendors',
    )
    vendor_has_matches = fields.Boolean(
        compute='_compute_vendor_match_ids',
        string='Matching vendors',
    )
    vendor_default_name = fields.Char(
        compute='_compute_vendor_match_ids',
        string='Matching vendors',
    )
    vendor_id = fields.Many2one(
        'res.partner', string='Vendor on the bill', ondelete='set null',
    )
    ticket_number = fields.Char(string='Ticket number')
    ticket_date = fields.Char(string='Date')
    ticket_time = fields.Char(string='Time')
    voice_note = fields.Text(string='Voice note')
    pay_note = fields.Text(string='Payment note')
    has_payment = fields.Boolean(string='Payment slip')
    issuer_vat = fields.Char(string='Establishment VAT')
    company_vat = fields.Char(
        string='Our VAT',
        help='This company\'s VAT, when the document prints it.',
    )
    is_invoice = fields.Boolean(
        string='Our tax ID',
        readonly=True,
        help='The document carries this company\'s tax ID.',
    )
    amount_untaxed = fields.Float(string='Untaxed', digits='Account')
    amount_tax = fields.Float(string='VAT', digits='Account')
    amount_total = fields.Float(string='Total', digits='Account')
    to_bill = fields.Boolean(string='To bill')
    billed_at = fields.Datetime(string='Billed at', readonly=True)
    move_id = fields.Many2one(
        'account.move', string='Bill', readonly=True, ondelete='set null',
    )
    corrected = fields.Char(
        string='Corrected by hand', readonly=True, copy=False,
        help='Fields someone changed in Odoo. Pressing Odoo again or reading the photo '
             'again leaves them as they are.',
    )
    odoo_changed = fields.Boolean(
        string='Changed in Odoo', copy=False,
        help='Someone edited the bill in Odoo. The phone keeps the row locked.',
    )
    is_billed = fields.Boolean(
        string='Billed', compute='_compute_is_billed',
        store=True, index=True,
    )
    fingerprint = fields.Char(string='Fingerprint', required=True, index=True)
    source_batch_id = fields.Integer(
        string='Capture batch',
        help='The capture pile on the phone this ticket was sent from. '
             'Another pile of the same person does not take it.',
    )
    source_line_id = fields.Integer(string='Source line', index=True)
    scan_no = fields.Integer(
        string='Scan', index=True, copy=False,
        help='The number Odoo gave the photo. A new reading or a note of '
             'that photo updates this row. It is not a hash of the text.',
    )
    scan_id = fields.Many2one(
        'scan.document', string='Row in Scans', readonly=True, copy=False, ondelete='set null',
    )
    pay_total = fields.Float(string='Payment', digits='Account')
    pay_when = fields.Char(string='Paid at')
    pay_bank = fields.Char(
        string='Bank',
        help='The bank or acquirer printed on the slip. Not looked up '
             'in the bank list.',
    )
    pay_card = fields.Char(
        string='Card',
        help='The card as printed, usually only the last digits.',
    )
    pay_debit_credit = fields.Char(
        string='How paid',
        help='How it was paid as printed. Any scheme the slip shows, '
             'not a debit or credit list.',
    )
    pay_merchant = fields.Char(string='Merchant')
    pay_sn = fields.Char(string='Serial')
    pay_tvp = fields.Char(
        string='TPV',
        help='The terminal number printed as TPV or TVP.',
    )
    document_text = fields.Text(string='Text', readonly=True)
    document_json = fields.Text(string='JSON', readonly=True)
    document_pdf = fields.Binary(string='PDF', readonly=True, attachment=True)
    document_pdf_name = fields.Char(string='PDF name')
    image = fields.Binary(string='Image', readonly=True, attachment=True)
    scan_reading = fields.Text(
        string='Scanned data', compute='_compute_scan_reading',
        help='The reading as the phone shares it: the kind, then every fact read on the photo.',
    )
    slip_reading = fields.Text(
        string='Payment slip reading', compute='_compute_scan_reading',
        help='The card slip that pays this ticket, as the phone shares it.',
    )
    legacy_id = fields.Integer(
        string='Old ticket', readonly=True, copy=False, index=True,
        help='The Secretary ticket this row was imported from.',
    )

    _sql_constraints = [
        (
            'fingerprint_uniq',
            'unique(fingerprint)',
            'This ticket is already stored.',
        ),
    ]

    @api.depends('document_json', 'source_line_id')
    def _compute_scan_reading(self):
        Line = self.env['secretary.scan.batch.line'].sudo()
        for rec in self:
            try:
                stored = json.loads(rec.document_json or '{}')
            except (ValueError, TypeError):
                stored = {}
            if not isinstance(stored, dict):
                stored = {}
            facts = stored.get('fields') if isinstance(stored.get('fields'), dict) else {}
            rec.scan_reading = _reading_text(stored.get('kind'), facts)
            pago = Line.browse()
            if rec.source_line_id:
                expense = Line.browse(rec.source_line_id).exists()
                if expense:
                    pago = Line.search([
                        ('pay_for_id', '=', expense.id), ('kind', '=', 'pago'),
                    ], limit=1)
            try:
                paid = json.loads(pago.fields_json or '{}') if pago else {}
            except (ValueError, TypeError):
                paid = {}
            rec.slip_reading = _reading_text('pago', paid if isinstance(paid, dict) else {})

    @api.depends('move_id', 'move_id.state')
    def _compute_is_billed(self):
        for rec in self:
            move = rec.move_id
            rec.is_billed = bool(move) and move.state != 'cancel'

    def _account_state(self):
        self.ensure_one()
        move = self.move_id
        if move and move.state == 'posted':
            return 'posted'
        if move and move.state != 'cancel':
            return 'draft'
        return 'open'

    # ── Scans: the ticket's row in the register ──────────────────────────

    @api.model
    def _scan_kind_label(self):
        return _('Tickets')

    def _scan_witness(self):
        """The ticket's row in Scans follows it: handed in, read, billed.

        One row per ticket, with what the person handed in: the photos, the
        original PDF and the pin of where it was taken. The reading is the
        JSON as stored. The register is a witness: if it fails, the ticket
        stays as it is.
        """
        Scan = self.env['scan.document']
        for rec in self.sudo():
            try:
                with self.env.cr.savepoint():
                    rec._scan_witness_one(Scan)
            except Exception:
                _logger.warning('pns_bills: ticket %s not written in Scans', rec.id, exc_info=True)

    def _scan_not_read(self, reason):
        """Reading again gave nothing usable. Scans decides: Error, or a note on a read row.

        A witness too: if Scans fails, the reread goes on.
        """
        for rec in self.sudo().filtered('scan_id'):
            try:
                with rec.env.cr.savepoint():
                    rec.scan_id._scan_failed(reason)
            except Exception:
                _logger.warning('pns_bills: failed read of ticket %s not written in Scans', rec.id, exc_info=True)

    def _scan_witness_one(self, Scan):
        files, links = self._scan_originals()
        if not self.scan_id:
            if not files:
                # The photos are put on the ticket after it is created; the row waits for them.
                return
            scan = Scan.with_company(self.sender_id.company_id or self.env.company)._scan_receive(
                self._name, files, links=links,
                name=' '.join(bit for bit in (_('Ticket'), self.issuer_name, self.ticket_date) if bit),
                user=self.sender_id, when=self.sent_at,
                door=_('Phone') if self.source_batch_id else _('File import'),
            )
            self.write({'scan_id': scan.id})
        else:
            self.scan_id._scan_add(files, links)
        reading = self._scan_json()
        if reading:
            self.scan_id._scan_read(reading)
        if self.is_billed:
            self.scan_id._scan_converted(self.move_id)

    def _scan_originals(self):
        """``(files, links)`` as handed in: the loose photos and PDFs, and the map pins.

        The same the bill gets (``_copy_files``). The PDF made from the text,
        the json and the zip are not what someone handed in.
        """
        files, links = [], []
        loose = self.env['ir.attachment'].sudo().search([
            ('res_model', '=', self._name),
            ('res_id', '=', self.id),
            ('res_field', '=', False),
        ], order='id')
        for att in loose:
            if att.type == 'url':
                if att.url:
                    links.append((att.name or _('Capture location'), att.url))
                continue
            mime = att.mimetype or ''
            name = (att.name or '').lower()
            if mime == 'application/pdf' or name.endswith('.pdf'):
                mime = 'application/pdf'
            elif not mime.startswith('image/') and not name.endswith(
                ('.jpg', '.jpeg', '.png', '.webp', '.gif'),
            ):
                continue
            elif not mime.startswith('image/'):
                mime = 'image/jpeg'
            files.append((att.name, bytes(att.raw or b''), mime))
        if not files and self.image:
            raw = _jpeg_bytes(self.image)
            files.append(('ticket-%s.jpg' % self.id, raw, guess_mimetype(raw)))
        return files, links

    def _scan_json(self):
        """What was read: the kind and its facts, and the slip that pays it under ``pago``.

        The photo and the ids of the phone pile stay out, as in the ticket's own tab.
        """
        try:
            stored = json.loads(self.document_json or '{}')
        except (ValueError, TypeError):
            return self.document_json or None
        if not isinstance(stored, dict) or not stored:
            return stored or None
        reading = {'kind': stored.get('kind'), 'fields': stored.get('fields') or {}}
        pago = self._paying_slip()
        try:
            paid = json.loads(pago.fields_json or '{}') if pago else {}
        except (ValueError, TypeError):
            paid = {}
        if paid:
            reading['pago'] = paid
        return reading

    def _paying_slip(self):
        """The card slip of the phone pile that pays this ticket, if any."""
        Line = self.env['secretary.scan.batch.line'].sudo()
        expense = Line.browse(self.source_line_id).exists() if self.source_line_id else Line
        if not expense:
            return Line
        return Line.search([('pay_for_id', '=', expense.id), ('kind', '=', 'pago')], limit=1)

    @api.model
    def _scan_missing(self):
        """Every ticket without a row in Scans gets one. Run by each update.

        The tickets imported from Secretary are created without it.
        """
        self.sudo().search([('scan_id', '=', False)])._scan_witness()

    @api.model
    def _offered_on_phone(self, user):
        """Whether this user may start a ticket from the walkie.

        A ticket is a capture for billables, not an invoice. The right is
        the Odoo ACL on this model (Internal User). Making the bill stays
        with Accounting, on the bill wizard.
        """
        Model = self.with_user(user)
        try:
            check_access(Model, 'create')
        except AccessError:
            return False
        return True

    @api.model
    def _take_tickets(self, user, tickets, batch_id=None):
        """Store or update this card until its bill is posted.

        Other cards of the same person stay as they are. People keep one
        session, and a send must not rewrite yesterday's pile.
        """
        require_same_user(self.env, user)
        kept = 0
        skipped = 0
        lines = []
        coming = []
        for raw in tickets or []:
            if not isinstance(raw, dict):
                skipped += 1
                continue
            # Orphan pays are billables. Linked pays are not in this list
            # (the phone sends them as pay_line_id on the expense).
            coming.append(raw)
        if isinstance(tickets, list):
            self._drop_absent(
                user, [raw.get('track_id') for raw in coming], batch_id,
            )
        for raw in coming:
            state = self._take_one(user, raw)
            if not state:
                skipped += 1
                continue
            kept += 1
            lines.append({
                'line_id': raw.get('line_id'),
                'track_id': state[0],
                'new': state[1],
            })
        return {'kept': kept, 'skipped': skipped, 'lines': lines}

    def _drop_absent(self, user, keep_ids, batch_id=None):
        """Open billables of this card that this send does not name.

        A row that already has a bill stays. Another card stays too.
        """
        try:
            batch_id = int(batch_id or 0)
        except (TypeError, ValueError):
            batch_id = 0
        if not user or not batch_id:
            return
        keep = set()
        for raw in keep_ids or []:
            try:
                number = int(raw or 0)
            except (TypeError, ValueError):
                continue
            if number:
                keep.add(number)
        rows = self.sudo().search([
            ('sender_id', '=', user.id),
            ('source_batch_id', '=', batch_id),
        ])
        gone = rows.filtered(
            lambda rec: rec.id not in keep and rec._account_state() == 'open'
        )
        if gone:
            gone.unlink()

    def _ask_decision(self, state, criteria, instructions):
        """The decision chain's ``(provider, answer)``. No answer is None."""
        return self.env['ai.execution.engine'].sudo()._choose(
            state, criteria, instructions, SECRETARY_AGENT_CODE,
        )

    def _choose_seller_tax_id(self, candidates, ours):
        """Ask which remaining id is the establishment's. Empty if dropped."""
        if not candidates:
            return ''
        criteria = {}
        by_path = {}
        for path, text, token in candidates:
            if path in criteria or path == 'none':
                continue
            if len(criteria) >= _CHOICE_CAP:
                return ''
            criteria[path] = '%s: %s' % (path, text)
            by_path[path] = token
        if len(by_path) < 2:
            return ''
        criteria['none'] = _SELLER_NONE
        state = 'Company tax id (already known, not the seller): %s\n%s' % (
            ours or '',
            '\n'.join(criteria[path] for path in by_path),
        )
        provider, answer = self._ask_decision(state, criteria, _SELLER_CHOICE)
        if answer is None:
            return ''
        choice = str(answer.get('choice') or '').strip()
        if not choice or choice == 'none' or choice not in by_path:
            return ''
        try:
            confidence = float(answer.get('confidence'))
            floor = float(provider.decision_min_confidence)
        except (TypeError, ValueError):
            return ''
        if confidence < floor:
            return ''
        return by_path[choice]

    @api.model
    def _month_words(self):
        """Month names in the languages installed on this database."""
        langs = self.env['res.lang'].get_installed()
        return month_words(tuple(sorted(code for code, _name in langs)))

    @api.model
    def _places_match(self, pay, ticket):
        """Ask the decision chain whether these two papers are the same place.

        True only on yes at or above the answering provider's confidence.
        No provider, every call failed or a low score is no.
        """
        from ..utils.pay_link import place_name, tax_id

        def _bit(label, fields):
            name = place_name(fields) or ''
            nif = tax_id(fields)
            line = '%s name: %s' % (label, name or '(none)')
            if nif:
                line += '\n%s tax id: %s' % (label, nif)
            return line

        provider, answer = self._ask_decision(
            '%s\n%s' % (_bit('Slip', pay), _bit('Bill', ticket)),
            {
                'yes': 'They are the same establishment.',
                'none': 'They are not the same establishment.',
            },
            'Are these two papers from the same establishment? '
            'The names may be printed in a different order. '
            'An extra word does not make them different: a trade '
            'name, a legal name, or a generic word such as '
            'restaurant. A shared distinctive word is enough to '
            'choose yes. Choose none when they do not share one.',
        )
        if answer is None:
            return False
        if str(answer.get('choice') or '').strip() != 'yes':
            return False
        try:
            confidence = float(answer.get('confidence'))
            floor = float(provider.decision_min_confidence)
        except (TypeError, ValueError):
            return False
        return confidence >= floor

    def _our_tax_id(self, fields, ours):
        """This company's tax id on the paper, or empty. No decision call."""
        ours = _vat_key(ours)
        if not ours:
            return ''
        for _path, _text, token in tax_candidates(fields, ours):
            if token == ours:
                return ours
        return ''

    def _seller_tax_id(self, fields, ours):
        """The establishment's tax id, or empty.

        The company's id is already known and is not this. One other id is
        the establishment. Several others are a choice.
        """
        ours = _vat_key(ours)
        rows = seller_candidates(fields, ours)
        tokens = []
        for _path, _text, token in rows:
            if token not in tokens:
                tokens.append(token)
        if not tokens:
            return ''
        if len(tokens) == 1:
            return tokens[0]
        return self._choose_seller_tax_id(rows, ours)

    def _stored_fields(self):
        """The reading saved with this ticket."""
        self.ensure_one()
        try:
            parsed = json.loads(self.document_json or '{}')
        except (ValueError, TypeError):
            return {}
        if not isinstance(parsed, dict):
            return {}
        fields_ = parsed.get('fields')
        return fields_ if isinstance(fields_, dict) else {}

    def _vat_for_ticket(self, ticket, company):
        """``(body, establishment vat, company vat)``.

        The two ids stay apart. The establishment is whoever issued the
        paper. The company id is this company's, when a field prints it.
        """
        fields_ = ticket.get('fields') if isinstance(ticket.get('fields'), dict) else {}
        ours = _vat_key(getattr(company, 'vat', None) or '')
        body = _body(ticket)
        company_vat = self._our_tax_id(fields_, ours)
        seller = self._seller_tax_id(fields_, ours)
        if not seller:
            nif = body.get('nif') or ''
            if nif and _vat_key(nif) != ours:
                seller = nif
        return body, seller, company_vat

    def _document_vals(self, ticket, body, is_invoice, fp):
        image = _image_b64(ticket.get('image'))
        fields_ = ticket.get('fields') if isinstance(ticket.get('fields'), dict) else {}
        note = str(fields_.get('nota') or '').strip()
        text = _plain(body)
        vals = {
            'kind': body['kind'] or False,
            'subkind': str(fields_.get('subkind') or '').strip()[:64] or False,
            'issuer_name': body['emisor'] or False,
            'ticket_number': str(fields_.get('numero') or '').strip() or False,
            'ticket_date': fields_.get('fecha') or False,
            'ticket_time': fields_.get('hora') or False,
            'voice_note': note or False,
            'issuer_vat': body['nif'] or False,
            'is_invoice': is_invoice,
            'amount_untaxed': body['base'],
            'amount_tax': body['iva'],
            'amount_total': body['total'],
            'fingerprint': fp,
            'document_json': json.dumps(
                ticket, ensure_ascii=False, default=str, indent=2,
            ),
            'document_text': text,
            'document_pdf': _pdf_b64(text),
            'document_pdf_name': 'ticket.pdf',
        }
        if image:
            vals['image'] = image
        try:
            vals['source_line_id'] = int(ticket.get('line_id') or 0)
            vals['source_batch_id'] = int(ticket.get('batch_id') or 0)
        except (TypeError, ValueError):
            pass
        return vals

    def _linked_slip(self, expense):
        """The slip that points at this expense. Read after pending writes."""
        lines = self.env['secretary.scan.batch.line'].sudo()
        if not expense or not expense.id:
            return lines.browse()
        flush = getattr(lines, 'flush_model', None) or getattr(lines, 'flush', None)
        if flush:
            try:
                flush(['pay_for_id', 'kind', 'batch_id'])
            except Exception:
                try:
                    flush()
                except Exception:
                    pass
        domain = [('pay_for_id', '=', expense.id), ('kind', '=', 'pago')]
        found = lines.browse()
        if expense.batch_id:
            found = lines.search(
                domain + [('batch_id', '=', expense.batch_id.id)], limit=1,
            )
        if not found:
            found = lines.search(domain, limit=1)
        return found

    def _apply_batch_pays(self, batch):
        """Slips onto facturables after the rows exist.

        Linked slip → payment fields on the expense's billable.
        Orphan slip → payment fields on its own billable (the slip is
        the facturable).
        """
        self = self.sudo()
        if not batch:
            return
        lines = self.env['secretary.scan.batch.line'].sudo()
        flush = getattr(lines, 'flush_model', None) or getattr(lines, 'flush', None)
        if flush:
            try:
                flush(['pay_for_id', 'kind'])
            except Exception:
                try:
                    flush()
                except Exception:
                    pass
        pays = lines.search([
            ('batch_id', '=', batch.id),
            ('kind', '=', 'pago'),
            ('pay_for_id', '!=', False),
        ])
        for pay in pays:
            self._apply_pay(pay.pay_for_id, pago=pay)
        alone = lines.search([
            ('batch_id', '=', batch.id),
            ('kind', '=', 'pago'),
            ('pay_for_id', '=', False),
        ])
        for pay in alone:
            rec = self._billable_of(pay)
            if rec:
                self._apply_pay(pay, rec=rec, pago=pay)

    def _pay_vals(self, expense, pago=None):
        """What the linked slip says, or nothing when there is no slip."""
        if pago is None:
            pago = self._linked_slip(expense)
        if not pago:
            return {
                'pay_total': 0.0,
                'pay_when': False,
                'pay_bank': False,
                'pay_card': False,
                'pay_debit_credit': False,
                'pay_merchant': False,
                'pay_sn': False,
                'pay_tvp': False,
                'has_payment': False,
                'pay_note': False,
            }
        from ..utils.pay_link import cents

        try:
            fields = json.loads(pago.fields_json or '{}')
        except (ValueError, TypeError):
            fields = {}
        if not isinstance(fields, dict):
            fields = {}
        amount = cents(fields.get('total'))
        when = ' '.join(
            bit for bit in (
                str(fields.get('fecha') or '').strip(),
                str(fields.get('hora') or '').strip(),
            ) if bit
        )
        said = (pago.note or '').strip()
        if not said:
            said = str(fields.get('nota') or '').strip()
        return {
            'pay_total': (amount or 0) / 100.0,
            'pay_when': when or False,
            'pay_bank': str(fields.get('banco') or '').strip() or False,
            'pay_card': str(fields.get('tarjeta') or '').strip() or False,
            'pay_debit_credit': (
                str(fields.get('medio') or fields.get('debito_credito') or '')
                .strip() or False
            ),
            'pay_merchant': str(fields.get('comercio') or '').strip() or False,
            'pay_sn': str(fields.get('sn') or '').strip() or False,
            'pay_tvp': str(fields.get('tvp') or '').strip() or False,
            'has_payment': True,
            'pay_note': said or False,
        }

    def _billable_of(self, line, hinted=0):
        """The facturable of this photo.

        The phone's number counts only when that row names this photo.
        A row that names no photo is left alone. A posted row wins, so a
        later send does not open a second one. The photo then remembers
        that id.
        """
        self = self.sudo()
        if not line:
            return self.browse()
        try:
            hinted = int(hinted or 0)
        except (TypeError, ValueError):
            hinted = 0
        owned = self.browse()
        if line.id and line.batch_id:
            owned = self.search([
                ('source_line_id', '=', line.id),
                ('source_batch_id', '=', line.batch_id.id),
            ])
        if hinted:
            found = self.browse(hinted).exists()
            if found and found.source_line_id == line.id and found.id not in owned.ids:
                owned |= found
        rec = self.browse()
        if owned:
            posted = owned.filtered(lambda row: row._account_state() == 'posted')
            if posted:
                rec = posted.sorted(key=lambda row: row.id)[-1:]
            elif hinted and hinted in owned.ids:
                rec = owned.filtered(lambda row: row.id == hinted)[:1]
            else:
                rec = owned.sorted(key=lambda row: row.id)[-1:]
        if rec and line.track_id != rec.id:
            line.sudo().write({'track_id': rec.id})
        elif not rec and line.track_id:
            line.sudo().write({'track_id': 0})
        return rec

    def unlink(self):
        """Dropping a facturable frees its photo. The next send opens a new row.

        Loose attachments (the walkie jpgs) are only linked by
        res_model + res_id. Odoo does not cascade that delete. Left
        behind, they would show again if a new row reused that id.
        """
        lines = self.env['secretary.scan.batch.line'].sudo().search([
            ('track_id', 'in', self.ids),
        ])
        if lines:
            lines.write({'track_id': 0})
        atts = self.env['ir.attachment'].sudo().search([
            ('res_model', '=', self._name),
            ('res_id', 'in', self.ids),
        ])
        if atts:
            atts.unlink()
        self.sudo().scan_id._scan_discarded()
        return super().unlink()

    def _doc_names(self, doc, fecha, hora):
        who = self.env.user.name or self.env.user.login or ''
        stem = _share_stem(doc, who)
        return {stem + '.jpg', _zip_name([doc], who, self._clock(fecha, hora))}

    def _own_file_names(self, rec):
        _kind, facts = _share_fields(rec)
        return self._doc_names(rec, facts.get('fecha'), facts.get('hora'))

    def _slip_file_names(self, pago):
        """Photo and zip names of this slip, the same ones the phone shares."""
        if not pago:
            return set()
        try:
            facts = json.loads(pago.fields_json or '{}')
        except (ValueError, TypeError):
            facts = {}
        if not isinstance(facts, dict):
            facts = {}

        class Doc(object):
            pass

        doc = Doc()
        doc.kind = 'pago'
        doc.document_json = json.dumps(
            {'kind': 'pago', 'fields': facts}, ensure_ascii=False,
        )
        doc.image = pago.image
        return self._doc_names(doc, facts.get('fecha'), facts.get('hora'))

    def _drop_named(self, target, names):
        if not target or not names:
            return
        self.env['ir.attachment'].sudo().search([
            ('res_model', '=', target._name),
            ('res_id', '=', target.id),
            ('name', 'in', list(names)),
            ('res_field', '=', False),
        ]).unlink()

    def _forget_note(self, target, said, keep=''):
        """Take one chatter line off. The ticket's own note stays."""
        text = (said or '').strip()
        if not target or not text or text == (keep or '').strip():
            return
        from odoo.tools import html2plaintext

        gone = target.env['mail.message']
        for message in target.message_ids:
            if html2plaintext(message.body or '').strip() == text:
                gone |= message
        if gone:
            gone.sudo().unlink()

    def _apply_pay(self, expense, drop_names=None, rec=None, pago=None):
        """The slip linked now, or none. A posted bill stays as it was.

        Files and the payment note follow that link. A slip that left
        takes its photo, its zip and its note with it. ``rec`` is the
        facturable just saved: the lookup must not pick another row.
        ``pago`` is that slip when the caller already has it.
        """
        self = self.sudo()
        if rec is not None:
            rec = rec.sudo()
            if not rec.ids:
                rec = self.browse()
        else:
            rec = self._billable_of(expense)
        # A posted bill stays. A draft still takes the slip photo and note.
        if not rec or rec._account_state() == 'posted':
            return
        if pago is None:
            pago = self._linked_slip(expense)
        old_note = (rec.pay_note or '').strip()
        rec.write(self._pay_vals(expense, pago))
        current = pago or self._linked_slip(expense)
        keep = self._own_file_names(rec)
        if current:
            keep |= self._slip_file_names(current)
        gone = set(drop_names or ())
        if expense.batch_id:
            for other in expense.batch_id.line_ids.filtered(
                lambda row: row.kind == 'pago'
            ):
                if current and other.id == current.id:
                    continue
                gone |= self._slip_file_names(other)
        gone -= keep
        draft = rec.move_id if rec.move_id and rec.move_id.state == 'draft' else False
        self._drop_named(rec, gone)
        if draft:
            self._drop_named(draft, gone)
        new_note = (rec.pay_note or '').strip()
        if draft and old_note and old_note != new_note:
            self._forget_note(draft, old_note, keep=rec.voice_note)
        if rec.has_payment:
            rec._attach_slip(expense, pago)
        if draft:
            rec._copy_files(draft)
            rec._post_voice_notes(draft)

    def _purchase_tax(self):
        """The purchase percent nearest the printed tax, within half a point.

        6.36 on 63.64 is 9.99, and the company's tax is 10. An exact match
        on the rounded rate misses it, so the bill stayed at the base.
        """
        self.ensure_one()
        if not self.amount_untaxed or not self.amount_tax:
            return self.env['account.tax']
        rate = 100.0 * self.amount_tax / self.amount_untaxed
        taxes = self.env['account.tax'].search([
            ('type_tax_use', '=', 'purchase'),
            ('amount_type', '=', 'percent'),
            ('company_id', '=', self.env.company.id),
        ])
        chosen = closest_percent(rate, [tax.amount for tax in taxes])
        if chosen is None:
            return self.env['account.tax']
        for tax in taxes:
            if abs(tax.amount - chosen) < 1e-6:
                return tax
        return self.env['account.tax']

    def _line_command(self, account):
        """One draft line. A real invoice keeps a purchase tax when one matches."""
        self.ensure_one()
        line = {
            'name': self._line_name(),
            'quantity': 1,
            'price_unit': self.amount_untaxed,
            'account_id': account.id,
        }
        tax = self._purchase_tax() if self.is_invoice else self.env['account.tax']
        if tax:
            line['tax_ids'] = [(6, 0, tax.ids)]
        return (0, 0, line)

    def _refresh_draft(self):
        """The bill is still a draft: every ticket on it is written again."""
        self.ensure_one()
        move = self.move_id
        if not move or move.state != 'draft':
            return
        account = False
        for line in move.invoice_line_ids:
            if line.account_id:
                account = line.account_id
                break
        if not account:
            return
        mates = self.search([('move_id', '=', move.id)])
        move.write({
            'invoice_line_ids': [(5, 0, 0)] + [
                rec._line_command(account) for rec in mates
            ],
        })
        mates._publish()
        mates._copy_files(move)
        mates._post_voice_notes(move)

    def _voice_note(self):
        """The spoken note. It does not belong on the bill line."""
        self.ensure_one()
        try:
            stored = json.loads(self.document_json or '{}')
        except (ValueError, TypeError):
            return ''
        if not isinstance(stored, dict):
            return ''
        fields_ = stored.get('fields') if isinstance(stored.get('fields'), dict) else {}
        return (self.voice_note or str(fields_.get('nota') or '')).strip()

    def _note_origin(self):
        """Who said it, in which app, and when the ticket was."""
        self.ensure_one()
        from odoo.addons.pns_secretary.utils.branding import read_branding

        app = read_branding(self.env).get('name') or 'PNS Secretary'
        user = self.sender_id.name or self.env.user.name or ''
        head = _('%(user)s in %(app)s') % {'user': user, 'app': app}
        when = ' '.join(
            bit for bit in ((self.ticket_date or '').strip(), (self.ticket_time or '').strip()) if bit
        )
        place = ' · '.join(
            bit for bit in (when, (self.issuer_name or '').strip(), (self.kind or '').strip()) if bit
        )
        return head, place

    def _post_voice_notes(self, move):
        """Notes land on the bill's chatter, with who and when.

        They stay on the billable form until this moment. A draft bill
        is written again, so the previous copy of these notes is removed
        first.
        """
        if not move:
            return
        from odoo.tools import html_escape

        Message = self.env['mail.message'].sudo()
        old = Message.search([
            ('model', '=', move._name),
            ('res_id', '=', move.id),
            ('body', 'ilike', 'secretary-note'),
        ])
        if old:
            old.unlink()
        mates = self.search([('move_id', '=', move.id)]) or self
        for rec in mates:
            notes = rec._voice_chatter() + rec._pay_lines()
            if not notes:
                continue
            head, place = rec._note_origin()
            parts = ['<span class="secretary-note"></span>', html_escape(head)]
            if place:
                parts.append(html_escape(place))
            parts.extend(html_escape(said) for said in notes)
            move.message_post(
                body='<p>%s</p>' % '<br/>'.join(parts),
                message_type='comment',
                subtype_xmlid='mail.mt_note',
            )

    def _put_attachment(self, target, name, raw, mimetype):
        Att = self.env['ir.attachment'].sudo()
        found = Att.search([
            ('res_model', '=', target._name),
            ('res_id', '=', target.id),
            ('name', '=', name),
        ], limit=1)
        # ``raw`` takes the bytes in every series; ``datas`` is gone in Odoo 20.
        vals = {'raw': raw, 'mimetype': mimetype}
        if found:
            found.write(vals)
            return
        Att.create(dict(vals, **{
            'name': name,
            'res_model': target._name,
            'res_id': target.id,
        }))

    def _drop_capture_links(self):
        """One photo, one pin. Leftover map URLs go before the current copy."""
        Att = self.env['ir.attachment'].sudo()
        for rec in self:
            found = Att.search([
                ('res_model', '=', rec._name),
                ('res_id', '=', rec.id),
                ('type', '=', 'url'),
                ('res_field', '=', False),
            ])
            if found:
                found.unlink()

    def _put_link(self, target, name, url):
        """A map link. Nothing is written into the filestore."""
        if not target or not url:
            return
        Att = self.env['ir.attachment'].sudo()
        found = Att.search([
            ('res_model', '=', target._name),
            ('res_id', '=', target.id),
            ('type', '=', 'url'),
            ('url', '=', url),
            ('res_field', '=', False),
        ], limit=1)
        if found:
            if found.name != name:
                found.write({'name': name})
            return
        Att.create({
            'name': name,
            'type': 'url',
            'url': url,
            'mimetype': 'text/html',
            'res_model': target._name,
            'res_id': target.id,
        })

    def _copy_last_place(self, batch):
        """One map link on this ticket: the last pin in the pile."""
        self.ensure_one()
        if not batch:
            return
        line = batch.last_place_line()
        if line:
            self._copy_place(line, self)

    def _copy_place(self, source, target, name=None):
        """The photo's map link, onto the facturable or the bill.

        The name stays the one the capture already has. A new label is
        only used when the caller passes one.
        """
        if not source or not target or not source.id:
            return
        atts = self.env['ir.attachment'].sudo().search([
            ('res_model', '=', source._name),
            ('res_id', '=', source.id),
            ('type', '=', 'url'),
            ('res_field', '=', False),
        ])
        for att in atts:
            if att.url:
                self._put_link(
                    target, name or att.name or _('Capture location'), att.url,
                )

    def _put_photo(self, target, doc, who):
        """The picture only. Zip, json and pdf stay off the attachments."""
        photo = _jpeg_bytes(getattr(doc, 'image', None))
        if not photo:
            return
        stem = _share_stem(doc, who)
        self._put_attachment(
            target, stem + '.jpg', photo, 'image/jpeg',
        )

    def _clear_loose_files(self):
        """Drop previous walkie files before a fresh copy.

        Photos, map links, zip, json and text go: a new send puts the
        current pictures and the last pin. Keeping old jpgs or capture
        URLs piled every re-read of the same row.
        """
        Att = self.env['ir.attachment'].sudo()
        for rec in self:
            loose = Att.search([
                ('res_model', '=', rec._name),
                ('res_id', '=', rec.id),
                ('res_field', '=', False),
            ])
            if loose:
                loose.unlink()

    def _clock(self, fecha, hora):
        day = printed_day(fecha, self._month_words())
        parts = str(hora or '').strip().replace('.', ':').split(':')
        if day and len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            return datetime(day.year, day.month, day.day, int(parts[0]), int(parts[1][:2]))
        raw = fields.Datetime.now()
        if not isinstance(raw, datetime):
            raw = datetime.strptime(str(raw)[:19], '%Y-%m-%d %H:%M:%S')
        return fields.Datetime.context_timestamp(self, raw)

    def _chatter_notes(self):
        """The ticket note and, when linked, the payment note. Both."""
        self.ensure_one()
        out = []
        for said in (self.voice_note, self.pay_note):
            text = (said or '').strip()
            if text and text not in out:
                out.append(text)
        return out

    def _voice_chatter(self):
        """Purchase and payment voice notes, each marked as said in the app."""
        self.ensure_one()
        rows = []
        purchase = self._voice_note()
        if purchase:
            rows.append(_('Voice note from the app (purchase): %s') % purchase)
        payment = (self.pay_note or '').strip()
        if payment and payment != purchase:
            rows.append(_('Voice note from the app (payment): %s') % payment)
        return rows

    def _pay_lines(self):
        """The bank and the card, only the parts the slip actually printed."""
        self.ensure_one()
        rows = []
        for label, value in (
            (_('Bank'), self.pay_bank),
            (_('Card'), self.pay_card),
            (_('How paid'), self.pay_debit_credit),
            (_('Merchant'), self.pay_merchant),
            (_('Serial'), self.pay_sn),
            (_('TPV'), self.pay_tvp),
        ):
            text = (value or '').strip()
            if text:
                rows.append('%s: %s' % (label, text))
        return rows

    def _name_places(self):
        """Every map link on this ticket is the place where the photo was taken."""
        self.ensure_one()
        label = _('Capture location')
        atts = self.env['ir.attachment'].sudo().search([
            ('res_model', '=', self._name),
            ('res_id', '=', self.id),
            ('type', '=', 'url'),
            ('res_field', '=', False),
        ])
        for att in atts:
            if att.url and att.name != label:
                att.write({'name': label})

    def _scan_line(self):
        """The one pile row this billable already names.

        That row stays the photographer's. Reading it here is the sudo:
        billing can open the billable without being that person.
        """
        self.ensure_one()
        Line = self.env.get('secretary.scan.batch.line')
        if Line is None or not self.source_line_id:
            return Line.browse() if Line is not None else None
        return Line.sudo().browse(self.source_line_id).exists()

    def _publish(self):
        """The photos on the billable. Notes stay in its fields."""
        who = self.env.user.name or self.env.user.login or ''
        self._clear_loose_files()
        for rec in self:
            rec._put_photo(rec, rec, who)
            expense = rec._scan_line()
            if expense:
                rec._attach_slip(expense)
                rec._copy_last_place(expense.batch_id)
            rec._name_places()
            for said in rec._chatter_notes():
                rec._forget_note(rec, said)
        self._scan_witness()

    def _attach_slip(self, expense, pago=None, target=None):
        """The slip's photo, on the ticket it pays or on the bill."""
        self.ensure_one()
        if pago is None:
            pago = self._linked_slip(expense)
        if not pago:
            return
        where = target or self
        try:
            facts = json.loads(pago.fields_json or '{}')
        except (ValueError, TypeError):
            facts = {}
        if not isinstance(facts, dict):
            facts = {}

        class Doc(object):
            pass

        doc = Doc()
        doc.kind = 'pago'
        doc.document_json = json.dumps(
            {'kind': 'pago', 'fields': facts}, ensure_ascii=False,
        )
        doc.image = pago.image
        who = self.env.user.name or self.env.user.login or ''
        self._put_photo(where, doc, who)

    def _copy_files(self, move):
        """The photos and the original PDF go onto the bill. Zip, json and text do not."""
        if not move:
            return
        Att = self.env['ir.attachment'].sudo()
        loose = Att.search([
            ('res_model', '=', move._name),
            ('res_id', '=', move.id),
            ('res_field', '=', False),
        ])
        old = loose.filtered(
            lambda att: (att.mimetype or '') in (
                'application/zip', 'application/json', 'text/plain',
            ) or (att.name or '').lower().endswith(('.zip', '.json', '.txt'))
        )
        if old:
            old.unlink()
        last_url = ''
        for rec in self:
            files = Att.search([
                ('res_model', '=', rec._name),
                ('res_id', '=', rec.id),
                ('res_field', '=', False),
            ])
            for att in files:
                if att.type == 'url' and att.url:
                    last_url = att.url
                    rec._put_link(move, att.name or _('Capture location'), att.url)
                    continue
                mime = att.mimetype or ''
                name = (att.name or '').lower()
                is_pdf = mime == 'application/pdf' or name.endswith('.pdf')
                if is_pdf:
                    mime = 'application/pdf'
                elif not mime.startswith('image/') and not name.endswith(
                    ('.jpg', '.jpeg', '.png', '.webp', '.gif'),
                ):
                    continue
                elif not mime.startswith('image/'):
                    mime = 'image/jpeg'
                rec._put_attachment(move, att.name, bytes(att.raw or b''), mime)
            expense = rec._scan_line()
            if expense:
                rec._attach_slip(expense, target=move)
        if not last_url:
            return
        extra = Att.search([
            ('res_model', '=', move._name),
            ('res_id', '=', move.id),
            ('type', '=', 'url'),
            ('res_field', '=', False),
            ('url', '!=', last_url),
        ])
        if extra:
            extra.unlink()

    def _take_one(self, user, ticket):
        self = self.sudo()
        try:
            line_id = int(ticket.get('line_id') or 0)
            batch_id = int(ticket.get('batch_id') or 0)
            track_id = int(ticket.get('track_id') or 0)
        except (TypeError, ValueError):
            line_id = 0
            batch_id = 0
            track_id = 0
        Line = self.env.get('secretary.scan.batch.line')
        expense = Line.browse(line_id).exists() if Line is not None and line_id else (
            Line.browse() if Line is not None else False
        )
        if expense and expense.batch_id.user_id.id != user.id:
            expense = Line.browse() if Line is not None else False
        if expense and (expense.kind or '') == 'pago' and expense.pay_for_id:
            # Linked from another pile. The phone may not know yet; the
            # slip is part of that ticket, not a facturable of its own.
            return None
        rec = self.browse(track_id).exists() if track_id else self.browse()
        if rec and rec.sender_id.id != user.id:
            rec = self.browse()
        if ticket.get('hold'):
            if rec:
                return rec.id, False
            return None
        if not rec and line_id and batch_id:
            # Same person, same card, same photo. A bill, draft or posted,
            # stays as it is. The phone still learns the id.
            held = self.search([
                ('source_line_id', '=', line_id),
                ('source_batch_id', '=', batch_id),
                ('sender_id', '=', user.id),
            ], order='id desc', limit=1)
            if held and held._account_state() != 'open':
                if expense and expense.track_id != held.id:
                    expense.sudo().write({'track_id': held.id})
                return held.id, False
            if held:
                rec = held
        slip = self._linked_slip(expense) if expense else None
        fp = _fingerprint(ticket, slip)
        company = user.company_id or self.env.company
        body, seller_vat, company_vat = self._vat_for_ticket(ticket, company)
        vals = self._document_vals(ticket, body, bool(company_vat), fp)
        vals['issuer_vat'] = seller_vat or False
        vals['company_vat'] = company_vat or False
        if rec:
            # A bill already exists, draft or posted. Nothing is written.
            if rec._account_state() != 'open':
                return rec.id, False
            if rec.fingerprint == fp:
                if expense:
                    rec._drop_capture_links()
                    rec._copy_last_place(expense.batch_id)
                    rec._scan_witness()
                return rec.id, False
            vals['sent_at'] = fields.Datetime.now()
            vals.pop('scan_no', None)
            try:
                rec._paper_write(vals)
            except Exception:
                safe = dict(vals)
                safe.pop('fingerprint', None)
                try:
                    rec._paper_write(safe)
                except Exception:
                    return rec.id, False
            self._stamp_pay(line_id, rec)
            rec._publish()
            rec._refresh_draft()
            return rec.id, False
        try:
            with self.env.cr.savepoint():
                rec = self.create(dict(vals, **{
                    'sent_at': fields.Datetime.now(),
                    'sender_id': user.id,
                    'spender_id': user.id,
                }))
        except Exception:
            _logger.exception(
                'pns_bills could not open a facturable for photo %s', line_id,
            )
            found = self.search([
                ('fingerprint', '=', fp),
                ('source_line_id', '=', line_id),
                ('source_batch_id', '=', batch_id),
            ], limit=1) if line_id else self.browse()
            if not found:
                # The same paper already lives on another card. Creating
                # again hits the unique fingerprint and used to fail the
                # whole send.
                same = self.search([('fingerprint', '=', fp)], limit=1)
                if same:
                    if expense and expense.track_id != same.id:
                        expense.sudo().write({'track_id': same.id})
                    return same.id, False
                raise
            if expense and expense.track_id != found.id:
                expense.sudo().write({'track_id': found.id})
            if found._account_state() != 'open':
                return found.id, False
            vals['sent_at'] = fields.Datetime.now()
            found._paper_write(vals)
            self._stamp_pay(line_id, found)
            found._publish()
            found._refresh_draft()
            return found.id, False
        if not rec.scan_no:
            rec.write({'scan_no': rec.id})
        if expense and expense.track_id != rec.id:
            expense.sudo().write({'track_id': rec.id})
        self._stamp_pay(line_id, rec)
        rec._publish()
        return rec.id, True

    def _stamp_pay(self, line_id, rec=None):
        Line = self.env.get('secretary.scan.batch.line')
        if Line is None or not line_id:
            return
        try:
            want = int(line_id)
        except (TypeError, ValueError):
            return
        expense = Line.sudo().browse(want).exists()
        if not expense:
            return
        if (expense.kind or '') == 'pago' and not expense.pay_for_id:
            self._apply_pay(expense, rec=rec, pago=expense)
            return
        self._apply_pay(expense, rec=rec)

    def _label(self):
        self.ensure_one()
        return ' '.join(
            bit for bit in (self.kind, self.issuer_vat, str(self.id)) if bit
        )

    def _open_moves(self, moves):
        field = self.env['ir.ui.view']._fields['type']
        kinds = field.selection
        if callable(kinds):
            kinds = kinds(self.env['ir.ui.view'])
        names = [key for key, _label in kinds]
        listing = 'list' if 'list' in names else 'tree'
        if len(moves) == 1:
            return {
                'type': 'ir.actions.act_window',
                'name': _('Vendor bill'),
                'res_model': 'account.move',
                'res_id': moves.id,
                'view_mode': 'form',
                'views': [(False, 'form')],
                'target': 'current',
            }
        return {
            'type': 'ir.actions.act_window',
            'name': _('Vendor bills'),
            'res_model': 'account.move',
            'view_mode': listing + ',form',
            'views': [(False, listing), (False, 'form')],
            'domain': [('id', 'in', moves.ids)],
            'target': 'current',
        }

    def _pick(self):
        """Which of the three selections this is. Empty if it does not fit."""
        if not self:
            return None
        if any(rec.move_id for rec in self):
            raise UserError(_(
                'Nothing was billed.\n%s'
            ) % '\n'.join(
                _('%s is already billed.') % rec._label()
                for rec in self if rec.move_id
            ))
        kinds = set()
        vats = set()
        for rec in self:
            vat = (rec.issuer_vat or '').strip()
            if not vat:
                kinds.add('nonif')
            elif rec.is_invoice:
                kinds.add('invoice')
                vats.add(vat)
            else:
                kinds.add('vendor')
                vats.add(vat)
        if len(kinds) != 1:
            raise UserError(_(
                'Nothing was billed.\nThe selection mixes different kinds of ticket.'
            ))
        kind = kinds.pop()
        if kind == 'invoice' and len(self) != 1:
            raise UserError(_(
                'Nothing was billed.\nAn invoice can only be billed on its own.'
            ))
        if kind == 'vendor' and len(vats) != 1:
            raise UserError(_(
                'Nothing was billed.\nOnly tickets with the same vendor tax ID can share a bill.'
            ))
        return kind

    def _line_name(self):
        self.ensure_one()
        body = {}
        stored = {}
        try:
            parsed = json.loads(self.document_json or '{}')
            if isinstance(parsed, dict):
                stored = parsed
                body = _body(stored)
        except (ValueError, TypeError):
            body = {}
        bits = [
            self.kind or '',
            str(body.get('fecha') or ''),
            str(body.get('hora') or ''),
            ('%.2f' % self.amount_total) if self.amount_total else '',
        ]
        return ' '.join(bit for bit in bits if bit) or _('Ticket')

    def _trade_names(self):
        """Legal name and shop name from the reading, then the stored issuer."""
        self.ensure_one()
        names = []
        try:
            stored = json.loads(self.document_json or '{}')
            fields_ = stored.get('fields') if isinstance(stored, dict) else {}
            if isinstance(fields_, dict):
                for key in ('razon_social', 'emisor', 'comercio'):
                    bit = str(fields_.get(key) or '').strip()
                    if bit and bit not in names:
                        names.append(bit)
        except (ValueError, TypeError):
            pass
        issuer = (self.issuer_name or '').strip()
        if issuer and issuer not in names:
            names.append(issuer)
        return names

    def _vendor_by_vat(self):
        """The contact whose tax id is the establishment's. Name is not a match."""
        self.ensure_one()
        seller = _vat_key(self.issuer_vat)
        company_vat = _vat_key(self.env.company.vat or '')
        if not seller or seller == company_vat:
            return self.env['res.partner'].browse()
        return _partners_by_vat(self.env['res.partner'], seller)

    def _fill_vendor(self):
        """One contact with this tax id becomes the vendor on the bill.

        A vendor already chosen stays. Several contacts with the same tax
        id are not a guess. None stays empty until the bill asks for one.
        """
        if self.env.context.get('bill_vendor_fill'):
            return
        for rec in self.filtered(lambda row: not row.vendor_id):
            found = rec._vendor_by_vat()
            if len(found) == 1:
                rec.with_context(bill_vendor_fill=True).write({
                    'vendor_id': found.id,
                })

    def _vendor_matches(self):
        """Partners that look like the establishment on this ticket."""
        self.ensure_one()
        Partner = self.env['res.partner']
        found = self._vendor_by_vat()
        for name in self._trade_names():
            found |= Partner.search([('name', 'ilike', name)])
        return found

    @api.depends('issuer_name', 'issuer_vat', 'document_json')
    def _compute_vendor_match_ids(self):
        """Partners the lupa offers first. The paper name is not one of them."""
        for rec in self:
            found = rec._vendor_matches()
            rec.vendor_match_ids = found
            rec.vendor_has_matches = bool(found)
            names = rec._trade_names()
            rec.vendor_default_name = names[0] if names else ''

    @api.model_create_multi
    def create(self, vals_list):
        """Billing creates by hand. The phone creates as the system, in ``_take_one``.

        The create right of every internal user only says who may use the
        walkie; it is not a way to write who sent a row or which bill it has.
        """
        if not self.env.su and not self.env.user.has_group('account.group_account_invoice'):
            raise AccessError(_('Billables come from the phone or from Accounting.'))
        recs = super().create(vals_list)
        recs._fill_vendor()
        return recs

    def write(self, vals):
        touched = set(vals) & set(_PAPER)
        for rec in self.filtered(lambda rec: touched):
            had = set(filter(None, (rec.corrected or '').split(',')))
            if not touched <= had:
                super(BillTicket, rec).write({'corrected': ','.join(sorted(had | touched))})
        res = super().write(vals)
        if 'vendor_id' not in vals:
            self._fill_vendor()
        if set(vals) & _SCAN_WITNESSED:
            self._scan_witness()
        return res

    def _paper_write(self, vals):
        """What the paper says, except the fields someone corrected by hand."""
        for rec in self:
            had = rec.corrected
            hand = set(filter(None, (had or '').split(',')))
            rec.write({key: value for key, value in vals.items() if key not in hand})
            if rec.corrected != had:
                rec.write({'corrected': had})

    def read(self, fields=None, load='_classic_read'):
        self._fill_vendor()
        return super().read(fields, load=load)

    def _reread_photo(self):
        """Read this ticket's photo again. An error sentence, or empty.

        The photo is read and split by the same save the phone uses.
        Linking a payment afterwards stays a separate gesture.
        """
        self.ensure_one()
        raw = _image_b64(self.image)
        if not raw:
            return _('%s has no photo.') % self._label(), ''
        line = self._scan_line()
        root = line
        if line and line.born_from_id and line.born_from_id.batch_id == line.batch_id:
            root = line.born_from_id
        image = (root.image or raw) if root and root.batch_id else raw
        from odoo.addons.pns_secretary.utils.image_read import read_image

        # The phone drops its lock before this call. Holding the row
        # across it is what raised "could not serialize access".
        content, err = read_image(
            self.env, self._capture_message(), [image],
        )
        if root and root.batch_id:
            return self._commit_reread(root.id, content, err)
        from ..utils.ticket_read import peel_ticket_readings

        readings = peel_ticket_readings(content or '')
        if not readings:
            why = err or _('the reader returned nothing')
            self._scan_not_read(why)
            return _('%s was not read (%s).') % (self._label(), why), ''
        kind, facts = readings[0]
        note = self._write_sheet(kind, facts, image, self.source_line_id)
        if note:
            return note, ''
        born = []
        for kind, facts in readings[1:]:
            rec = self._born_sheet(kind, facts, image, None)
            if rec:
                born.append('%s %s' % (rec.kind or kind, rec.id))
        extra = ''
        if born:
            extra = _('Another sheet was stored: %s.') % ', '.join(born)
        return '', extra

    def _commit_reread(self, root_id, content, err):
        """Save the reading on a new cursor, as the phone does after the call.

        The wizard cursor stays open for the whole read. Writing the pile
        row there collides with the phone. This cursor starts after the
        call, writes, and commits. One retry covers a second collision.
        """
        import psycopg2

        from odoo.addons.pns_secretary.utils.thread_env import registry_of

        dbname = self.env.cr.dbname
        uid = self.env.uid
        context = dict(self.env.context)
        ticket_id = self.id
        last = None
        for _attempt in (1, 2):
            try:
                with registry_of(dbname).cursor() as cr:
                    env = api.Environment(cr, uid, context)
                    ticket = env['bill.ticket'].browse(ticket_id)
                    root = env['secretary.scan.batch.line'].sudo().browse(root_id).exists()
                    if not root or not root.batch_id:
                        why = err or _('the reader returned nothing')
                        ticket._scan_not_read(why)
                        return _('%s was not read (%s).') % (ticket._label(), why), ''
                    root.batch_id._queue_line(root, reread=True)
                    root.sudo().write({'state': 'running'})
                    root.batch_id._save_read(
                        root.id, root.read_token or 0, content, err,
                    )
                    try:
                        root.invalidate_recordset()
                    except AttributeError:
                        root.invalidate_cache()
                    root = root.exists()
                    if not root or root.state == 'error' or not root.kind:
                        why = (root.error if root else '') or err or _(
                            'the reader returned nothing',
                        )
                        ticket._scan_not_read(why)
                        cr.commit()
                        return _('%s was not read (%s).') % (ticket._label(), why), ''
                    own = root
                    if ticket.source_line_id and ticket.source_line_id != root.id:
                        kept = env['secretary.scan.batch.line'].sudo().browse(
                            ticket.source_line_id,
                        ).exists()
                        if kept:
                            own = kept
                    born = ticket._facturables_from_read(root)
                    failed = ticket._write_from_line(own)
                    cr.commit()
                    if failed:
                        return failed, ''
                    return '', born
            except psycopg2.Error as exc:
                last = exc
                if getattr(exc, 'pgcode', None) != '40001':
                    raise
        raise last

    def _facturables_from_read(self, root):
        """A billable for each further sheet the shared save just stored."""
        Line = root.env['secretary.scan.batch.line'].sudo()
        labels = []
        children = Line.search([('born_from_id', '=', root.id)], order='sequence, id')
        for child in children:
            if self.search([('source_line_id', '=', child.id)], limit=1):
                continue
            try:
                facts = json.loads(child.fields_json or '{}')
            except (ValueError, TypeError):
                facts = {}
            if not isinstance(facts, dict):
                facts = {}
            rec = self._born_sheet(child.kind, facts, child.image or root.image, child)
            if rec:
                labels.append('%s %s' % (rec.kind or child.kind, rec.id))
        if not labels:
            return ''
        return _('Another sheet was stored: %s.') % ', '.join(labels)

    def _write_from_line(self, line):
        """This billable takes the sheet the shared save put on its row."""
        try:
            facts = json.loads(line.fields_json or '{}')
        except (ValueError, TypeError):
            facts = {}
        if not isinstance(facts, dict):
            facts = {}
        return self._write_sheet(line.kind, facts, line.image or self.image, line.id)

    def _write_sheet(self, kind, facts, image, line_id):
        """Put one already-read sheet on this billable. An error, or empty."""
        facts = dict(facts or {})
        ticket = {
            'kind': kind,
            'fields': facts,
            'image': image or self.image,
            'line_id': line_id or self.source_line_id,
            'batch_id': self.source_batch_id,
        }
        fp = _fingerprint(ticket)
        other = self.search([
            ('fingerprint', '=', fp), ('id', '!=', self.id),
        ], limit=1)
        if other:
            why = _('this reading is already stored')
            self._scan_not_read(why)
            return _('%s was not read (%s).') % (self._label(), why)
        body, seller, company = self._vat_for_ticket(ticket, self.env.company)
        vals = self._document_vals(ticket, body, bool(company), fp)
        vals['issuer_vat'] = seller or False
        vals['company_vat'] = company or False
        self._paper_write(vals)
        self._publish()
        return ''

    def _born_sheet(self, kind, facts, image, line=None):
        """One more whole sheet from this photo, as its own billable."""
        self.ensure_one()
        facts = dict(facts or {})
        if not str(facts.get('nota') or '').strip() and self.voice_note:
            facts['nota'] = self.voice_note
        ticket = {
            'kind': kind,
            'fields': facts,
            'image': image or self.image,
            'line_id': line.id if line else 0,
            'batch_id': self.source_batch_id,
        }
        fp = _fingerprint(ticket)
        if self.search([('fingerprint', '=', fp)], limit=1):
            return self.browse()
        body, seller, company = self._vat_for_ticket(ticket, self.env.company)
        vals = self._document_vals(ticket, body, bool(company), fp)
        vals.update({
            'issuer_vat': seller or False,
            'company_vat': company or False,
            'sent_at': self.sent_at,
            'sender_id': self.sender_id.id,
            'spender_id': self.spender_id.id,
        })
        rec = self.create(vals)
        rec.write({'scan_no': rec.id})
        rec._publish()
        return rec

    def action_reread(self):
        """Open the progress window and read the selected photos there.

        The Action menu. A billed ticket stays. The row button is not
        there: this is rare, and the list is for billing.
        """
        if not self:
            raise UserError(_('Select at least one ticket.'))
        if self.filtered('is_billed'):
            raise UserError(_('A billed ticket is not read again.'))
        wizard = self.env['bill.ticket.reread'].create({
            'ticket_ids': [(6, 0, self.ids)],
        })
        return wizard.action_start()

    def action_create_bill(self):
        """Ask for the expense account, then one draft vendor bill.

        One ticket at a time. Grouping (e.g. informal slips without a tax
        ID) is a separate gesture when a bookkeeper asks for it. A tax id
        already in the address book fills the vendor. One that is not
        opens the short screen that creates the contact.
        """
        if len(self) != 1:
            raise UserError(_('Bill one ticket at a time.'))
        self._pick()
        self._fill_vendor()
        if not self.vendor_id:
            if len(self._vendor_by_vat()) > 1:
                raise UserError(_(
                    'More than one contact has this VAT. '
                    'Choose the vendor on the bill.'
                ))
            return self._open_new_vendor()
        return self._open_expense_account()

    def _open_expense_account(self):
        self.ensure_one()
        Bill = self.env['bill.ticket.bill']
        vals = Bill.default_get(['code_prefix', 'account_id', 'ticket_ids'])
        vals['ticket_ids'] = [(6, 0, self.ids)]
        bill = Bill.create(vals)
        bill._fill_recent()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Expense account'),
            'res_model': 'bill.ticket.bill',
            'res_id': bill.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

    def _open_new_vendor(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('New vendor'),
            'res_model': 'bill.ticket.vendor',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {'active_id': self.id},
        }

    def _bill_day(self):
        """The day printed on this ticket. The column wins over the raw reading."""
        self.ensure_one()
        months = self._month_words()
        found = printed_day(self.ticket_date, months)
        if found:
            return found
        try:
            stored = json.loads(self.document_json or '{}')
        except (ValueError, TypeError):
            return False
        if not isinstance(stored, dict):
            return False
        fields_ = stored.get('fields') if isinstance(stored.get('fields'), dict) else {}
        return printed_day(fields_.get('fecha'), months)

    def _bill_ref(self):
        """What Odoo treats as the vendor's invoice number.

        The number printed on the ticket is that number. Without one, the
        kind and the scan number keep two tickets from the same vendor
        on the same day apart.
        """
        self.ensure_one()
        printed = (self.ticket_number or '').strip()
        if printed:
            return printed
        number = str(self.scan_no or self.id or '')
        bits = [bit for bit in (self.kind or '', number) if bit]
        return ' '.join(bits) or False

    def _shrink_billed_photos(self):
        """The posted bill no longer needs the camera file.

        The phone shows this same picture. The next time it asks, it
        gets the small one.
        """
        Line = self.env.get('secretary.scan.batch.line')
        for rec in self.sudo():
            rec._shrink_binary_image()
            rec._shrink_loose_images(rec)
            if rec.move_id:
                rec._shrink_loose_images(rec.move_id)
            if Line is None or not rec.source_line_id:
                continue
            lines = Line.sudo().browse(rec.source_line_id).exists()
            lines |= Line.sudo().search([
                ('pay_for_id', '=', rec.source_line_id),
                ('kind', '=', 'pago'),
            ])
            for line in lines:
                shrunk = _shrink_stored_image(line.image)
                if shrunk and shrunk != line.image:
                    line.sudo().write({'image': shrunk})

    def _shrink_binary_image(self):
        self.ensure_one()
        body = _image_b64(self.image)
        if not body:
            return
        try:
            blob = base64.b64decode(body)
        except Exception:
            return
        small = shrink_photo_bytes(blob)
        if small == blob:
            return
        self.sudo().write({'image': base64.b64encode(small).decode()})

    def _shrink_loose_images(self, record):
        if not record or not record.id:
            return
        Att = self.env['ir.attachment'].sudo()
        files = Att.search([
            ('res_model', '=', record._name),
            ('res_id', '=', record.id),
            ('res_field', '=', False),
        ])
        for att in files:
            if att.type == 'url':
                continue
            mime = att.mimetype or ''
            name = (att.name or '').lower()
            if not (
                mime.startswith('image/')
                or name.endswith(('.jpg', '.jpeg', '.png', '.webp'))
            ):
                continue
            blob = bytes(att.raw or b'')
            if not blob:
                continue
            small = shrink_photo_bytes(blob)
            if len(small) >= len(blob):
                continue
            att.write({
                'raw': small,
                'mimetype': 'image/jpeg',
            })

    def _make_bill(self, account):
        """One draft. A real invoice stays alone; the rest share this account."""
        kind = self._pick()
        partner = self[0].vendor_id
        lines = []
        for rec in self:
            line = {
                'name': rec._line_name(),
                'quantity': 1,
                'price_unit': rec.amount_untaxed,
                'account_id': account.id,
            }
            if kind == 'invoice':
                tax = rec._purchase_tax()
                if tax:
                    line['tax_ids'] = [(6, 0, tax.ids)]
            lines.append((0, 0, line))
        day = self[0]._bill_day() if len(self) == 1 else False
        move = self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': partner.id or False,
            'invoice_date': day or False,
            'date': day or fields.Date.context_today(self),
            'ref': self[0]._bill_ref(),
            'bill_from_ticket': True,
            'invoice_line_ids': lines,
        })
        self.write({
            'billed_at': fields.Datetime.now(),
            'move_id': move.id,
            'to_bill': False,
        })
        # The bill is a new record. It receives copies. The facturable
        # stays as the capture left it.
        self._copy_files(move)
        self._post_voice_notes(move)
        return self._open_moves(move)

    def action_merge(self):
        """Keep the newest of each identical document. The rest go."""
        if len(self) < 2:
            raise UserError(_('Select at least two tickets.'))
        groups = {}
        for rec in self:
            groups.setdefault(rec.fingerprint, self.browse())
            groups[rec.fingerprint] |= rec
        for rows in groups.values():
            if len(rows) < 2:
                continue
            ordered = rows.sorted(key=lambda row: (row.sent_at, row.id), reverse=True)
            keeper = ordered[0]
            drop = ordered[1:]
            billed = drop.filtered('move_id')
            if keeper.move_id and billed:
                raise UserError(_(
                    '%s and another copy are already billed.'
                ) % keeper._label())
            if not keeper.move_id and billed:
                donor = billed.sorted(
                    key=lambda row: (row.sent_at, row.id), reverse=True,
                )[0]
                keeper.write({
                    'move_id': donor.move_id.id,
                    'billed_at': donor.billed_at,
                })
            drop.unlink()
        return {'type': 'ir.actions.client', 'tag': 'reload'}

    def action_link_pays(self):
        """Put each loose slip on its ticket, whatever pile each came in.

        Two marked rows, one slip and one expense, use the same rule as a
        finger on the phone: the same cents. The day does not matter.
        Any other selection uses the automatic rule. The slip's photo
        line points at the ticket's line, so the ticket takes the
        payment and the slip photo. The slip's own facturable goes.
        """
        from ..utils.pay_link import chosen_links, pay_minutes

        check_access(self, 'write')
        hand = self._pointed_pair()
        if hand is not None:
            linked, made = hand
            note = self.env['bill.ticket.link'].create({
                'made': made,
                'total': made,
                'pending': 0,
                'state': 'done',
                'detail': '\n'.join(linked),
            })
            return note._open()

        Line = self.env['secretary.scan.batch.line'].sudo()
        # The phone paints kind on the card. A click on the tickets of that
        # card still has to see those payments. Pairing is the next step.
        chosen = self.sudo()
        batches = [bid for bid in set(chosen.mapped('source_batch_id')) if bid]
        if batches:
            chosen |= self.sudo().search([
                ('source_batch_id', 'in', batches),
            ])
        slips = []
        tickets = []
        seated = []
        rows = []
        for rec in chosen:
            if rec._account_state() != 'open' or not rec.source_line_id:
                continue
            line = Line.browse(rec.source_line_id).exists()
            if not line or not line.kind:
                continue
            try:
                reading = json.loads(line.fields_json or '{}')
            except (ValueError, TypeError):
                reading = {}
            if not isinstance(reading, dict):
                reading = {}
            pin = line.capture_ll()
            if pin:
                reading['lat'], reading['lng'] = pin
            reading['scan_day'] = line._scan_day()
            if line.kind == 'pago':
                # pay_held only stops the phone from gluing it back.
                # This button is the manual link.
                if not line.pay_for_id:
                    slips.append((rec, line))
                    rows.append({
                        'id': rec.id,
                        'kind': 'pago',
                        'fields': reading,
                    })
            elif not rec.has_payment:
                # The phone already seated this slip. Same link, not a second rule.
                pago = self._linked_slip(line)
                if pago:
                    seated.append((rec, line, pago))
                else:
                    tickets.append((rec, line))
                    rows.append({
                        'id': rec.id,
                        'kind': line.kind,
                        'fields': reading,
                    })
        pairs = chosen_links(
            rows, self._places_match, self._month_words(), pay_minutes(self.env),
        ) if slips else []
        linked = []
        if not slips and not seated:
            linked.append(_('There is no payment in the selection.'))
        elif not pairs and not seated:
            linked.append(_('No payment match found.'))
        by_id = dict((rec.id, (rec, line)) for rec, line in slips + tickets)
        for pay_id, owe_id in pairs:
            pay_rec, pay_line = by_id[pay_id]
            owe_rec, owe_line = by_id[owe_id]
            pay_line.write({'pay_for_id': owe_line.id, 'pay_held': False})
            self._apply_pay(owe_line, rec=owe_rec, pago=pay_line)
            linked.append('%s → %s' % (
                pay_rec.issuer_name or pay_rec._label(),
                owe_rec.issuer_name or owe_rec._label(),
            ))
            self._drop_slip_facturable(pay_line, owe_rec, pay_rec)
        for owe_rec, owe_line, pago in seated:
            pay_rec = self._billable_of(pago)
            if pay_rec and pay_rec.id == owe_rec.id:
                pay_rec = self.browse()
            self._apply_pay(owe_line, rec=owe_rec, pago=pago)
            who = pay_rec.issuer_name or pay_rec._label() if pay_rec else (
                pago.kind or _('Payment')
            )
            linked.append('%s → %s' % (
                who, owe_rec.issuer_name or owe_rec._label(),
            ))
            self._drop_slip_facturable(pago, owe_rec, pay_rec)
        made = len(pairs) + len(seated)
        if made:
            linked.append(_('The separate payment record was removed.'))
        note = self.env['bill.ticket.link'].create({
            'made': made,
            'total': made,
            'pending': 0,
            'state': 'done',
            'detail': '\n'.join(linked),
        })
        return note._open()

    def _pointed_pair(self):
        """Two marked rows the person chose, or None when it is not that pair.

        One loose slip and one expense, both still open. The same cents
        links them. A different total is no match. Anything else is left
        to the automatic rule.
        """
        from ..utils.pay_link import same_total

        if len(self) != 2:
            return None
        Line = self.env['secretary.scan.batch.line'].sudo()
        slip = None
        expense = None
        for rec in self.sudo():
            if rec._account_state() != 'open':
                return None
            line = Line.browse(rec.source_line_id).exists() if rec.source_line_id else Line.browse()
            kind = self._marked_kind(rec, line)
            if not kind:
                return None
            if kind == 'pago':
                if slip or (line and line.pay_for_id):
                    return None
                slip = (rec, line)
                continue
            if expense or rec.has_payment:
                return None
            if line and self._linked_slip(line):
                return None
            expense = (rec, line)
        if not slip or not expense:
            return None
        pay_rec, pay_line = slip
        owe_rec, owe_line = expense
        if not same_total(self._pair_fields(pay_rec, pay_line), self._pair_fields(owe_rec, owe_line)):
            return [_('No payment match found.')], 0
        pay_who = pay_rec.issuer_name or pay_rec._label()
        owe_who = owe_rec.issuer_name or owe_rec._label()
        if pay_line and owe_line:
            pay_line.write({'pay_for_id': owe_line.id, 'pay_held': False})
            self._apply_pay(owe_line, rec=owe_rec, pago=pay_line)
            self._drop_slip_facturable(pay_line, owe_rec, pay_rec)
        else:
            self._give_pay(owe_rec, pay_rec)
            pay_rec.unlink()
        return [
            '%s → %s' % (pay_who, owe_who),
            _('The separate payment record was removed.'),
        ], 1

    def _marked_kind(self, rec, line):
        """What this marked row is.

        The list column is the facturable's kind. The pile photo can
        be gone, or its kind can be empty. Either word pago is the slip.
        """
        pile = ((line.kind if line else '') or '').strip().lower()
        label = (rec.kind or '').strip().lower()
        if pile == 'pago' or label == 'pago':
            return 'pago'
        return pile or label

    def _pair_fields(self, rec, line):
        """The reading used to compare two marked rows.

        The pile row when it is still there. Otherwise the reading kept
        on the facturable, and its total when that reading has none.
        """
        if line:
            return line._reading()
        fields = dict(rec._stored_fields())
        if fields.get('total') in (None, False, ''):
            fields['total'] = rec.amount_total
        return fields

    def _give_pay(self, owe, pay):
        """The expense takes the payment already stored on the slip row.

        Used when the pile photo is gone and there is no line to point at.
        """
        keys = (
            'pay_total', 'pay_when', 'pay_bank', 'pay_card',
            'pay_debit_credit', 'pay_merchant', 'pay_sn', 'pay_tvp',
            'pay_note',
        )
        vals = dict((key, pay[key]) for key in keys)
        if not vals['pay_total'] and not vals['pay_bank'] and not vals['pay_card']:
            from ..utils.pay_link import cents

            fields = pay._stored_fields()
            amount = cents(fields.get('total'))
            when = ' '.join(
                bit for bit in (
                    str(fields.get('fecha') or '').strip(),
                    str(fields.get('hora') or '').strip(),
                ) if bit
            )
            vals.update({
                'pay_total': (amount or 0) / 100.0,
                'pay_when': when or False,
                'pay_bank': str(fields.get('banco') or '').strip() or False,
                'pay_card': str(fields.get('tarjeta') or '').strip() or False,
                'pay_debit_credit': (
                    str(fields.get('medio') or fields.get('debito_credito') or '')
                    .strip() or False
                ),
                'pay_merchant': str(fields.get('comercio') or '').strip() or False,
                'pay_sn': str(fields.get('sn') or '').strip() or False,
                'pay_tvp': str(fields.get('tvp') or '').strip() or False,
                'pay_note': str(fields.get('nota') or '').strip() or False,
            })
        vals['has_payment'] = True
        owe.write(vals)

    def _drop_slip_facturable(self, pay_line, owe_rec, pay_rec=None):
        """The slip's own row goes. The expense keeps the payment."""
        gone = pay_rec or self.browse()
        if pay_line:
            gone |= self.sudo().search([
                ('source_line_id', '=', pay_line.id),
                ('id', '!=', owe_rec.id),
            ])
        if gone:
            gone.unlink()

    def action_unlink_pays(self):
        """Split a linked slip back into its own facturable.

        The expense keeps its photo and reading. The slip row still has
        its own photo and JSON, so the new row is that paper.
        """
        check_access(self, 'write')
        undone = []
        made = 0
        for rec in self.sudo():
            if rec._account_state() != 'open' or not rec.source_line_id:
                continue
            expense = self.env['secretary.scan.batch.line'].sudo().browse(
                rec.source_line_id,
            ).exists()
            pay = self._linked_slip(expense) if expense else self.env[
                'secretary.scan.batch.line'
            ]
            if not pay or not (pay.image or '').strip():
                continue
            try:
                reading = json.loads(pay.fields_json or '{}')
            except (ValueError, TypeError):
                reading = {}
            if not isinstance(reading, dict) or not reading:
                continue
            batch = pay.batch_id
            self._unlink_pay(batch, pay.id)
            self._apply_pay(expense, rec=rec)
            user = rec.sender_id or self.env.user
            state = self._take_one(user, {
                'kind': 'pago',
                'fields': reading,
                'image': pay.image,
                'line_id': pay.id,
                'batch_id': batch.id,
            })
            if not state:
                continue
            made += 1
            undone.append('%s ← %s' % (
                rec.issuer_name or rec._label(),
                reading.get('comercio') or reading.get('emisor') or _('Payment'),
            ))
        if not made:
            undone.append(_('There is no linked payment in the selection.'))
        note = self.env['bill.ticket.link'].create({
            'made': made,
            'total': made,
            'pending': 0,
            'state': 'done',
            'detail': '\n'.join(undone),
        })
        return note._open()

    def action_set_spender(self):
        """Ask who paid, then write it on every ticket that was marked."""
        if not self:
            raise UserError(_('Select at least one ticket.'))
        wizard = self.env['bill.ticket.spender'].create({
            'ticket_ids': [(6, 0, self.ids)],
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Set who paid'),
            'res_model': 'bill.ticket.spender',
            'res_id': wizard.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }


class BillTicketTools(models.TransientModel):
    """Billable tools. Create from a PDF or a picture that arrived by mail."""
    _name = 'bill.ticket.tools'
    _description = 'Billable tools'

    pdf_ids = fields.Many2many(
        'ir.attachment', 'bill_ticket_tools_pdf_rel', 'wizard_id', 'attachment_id',
        string='PDFs or pictures',
    )
    result = fields.Text(string='Result', readonly=True)
    created_ids = fields.Many2many(
        'bill.ticket', 'bill_ticket_tools_created_rel', 'wizard_id', 'ticket_id',
        string='Created', readonly=True,
    )
    state = fields.Selection(
        [('draft', 'Ready'), ('running', 'Reading'), ('done', 'Done')],
        default='draft', readonly=True,
    )
    pending = fields.Integer(string='Files left', readonly=True)
    total = fields.Integer(string='Files sent', readonly=True)
    made = fields.Integer(string='Billables made', readonly=True)

    def _reopen(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _('Billable tools'),
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

    def _read_pdf(self, raw):
        """``(kind, fields, picture b64, route, error)`` of one PDF.

        Two routes: the printed text when the PDF has it, else the pictures
        of its pages.
        """
        from odoo.addons.pns_base.utils.pdf_io import pdf_pictures, pdf_text

        text = pdf_text(raw)
        pictures = [] if text else pdf_pictures(raw)
        if not text and not pictures:
            return '', {}, False, '', self._no_renderer_hint() or _(
                'this server could not take text or page pictures out of it'
            )
        kind, facts, picture, route, err = self._read_scan(
            text, pictures, 'text' if text else 'pictures',
        )
        if text and facts:
            self._company_id_from_text(facts, text)
        return kind, facts, picture, route, err

    def _company_id_from_text(self, facts, text):
        """The company's tax id printed in the PDF text goes into the reading
        when the model left it out. The text is the paper; the model only
        summarises it."""
        from ..utils.tax_id import tax_tokens

        Ticket = self.env['bill.ticket']
        ours = _vat_key(self.env.company.vat or '')
        if not ours or Ticket._our_tax_id(facts, ours):
            return
        if ours in tax_tokens(text, ours):
            facts['company_vat'] = ours

    @staticmethod
    def _no_renderer_hint():
        """Why a PDF without text reads badly here, or '' when it can be drawn."""
        from odoo.addons.pns_base.utils.pdf_io import renderer

        if renderer():
            return ''
        return _(
            'this server has no PDF renderer: install poppler-utils (pdftoppm) '
            'or PyMuPDF so pages without text can be drawn and read'
        )

    def _read_scan(self, text, pictures, route):
        """The scan context over a text and/or JPEG pictures, as the phone reads."""
        from odoo.addons.pns_secretary.utils.image_read import read_image
        from ..utils.ticket_read import peel_ticket_payload

        message = self.env['bill.ticket']._capture_message()
        picture = base64.b64encode(pictures[0]).decode() if pictures else False
        if text and message:
            message = '%s\n\nDocument text, from a PDF:\n\n%s' % (message, text[:30000])
        images = [
            'data:image/jpeg;base64,%s' % base64.b64encode(jpeg).decode()
            for jpeg in pictures
        ]
        content, err = read_image(self.env, message, images)
        kind, facts, _rest = peel_ticket_payload(content or '')
        if not isinstance(facts, dict) or not facts:
            return '', {}, picture, route, err or _('the reader returned nothing')
        return kind or '', facts, picture, route, ''

    def _take_pdf(self, att):
        """One uploaded PDF or picture into a facturable.

        Returns ``(line, ticket, why)``: ``why`` says why the file was not read, else ''.
        """
        from odoo.addons.pns_base.utils.pdf_io import as_picture

        Ticket = self.env['bill.ticket'].sudo()
        name = att.name or 'invoice'
        raw = bytes(att.raw or b'')
        if raw.startswith(b'%PDF'):
            mimetype = 'application/pdf'
            kind, facts, picture, route, err = self._read_pdf(raw)
        else:
            jpeg = as_picture(raw)
            if not jpeg:
                why = _('neither a PDF nor a picture')
                return _('%s: neither a PDF nor a picture.') % name, Ticket.browse(), why
            mimetype = att.mimetype or 'image/jpeg'
            kind, facts, picture, route, err = self._read_scan('', [jpeg], 'picture')
        if not facts:
            return _('%s: not read (%s).') % (name, err), Ticket.browse(), err
        ticket = {'kind': kind, 'fields': facts, 'image': picture}
        if not _amount_printed(ticket):
            # Only a name came back: the model saw a logo, not the document.
            # A printed zero (a waived first payment) is a document.
            why = _('no amount was found in it')
            hint = self._no_renderer_hint() if route == 'pictures' else ''
            if hint:
                why = '%s; %s' % (why, hint)
            return _('%s: not read (%s).') % (name, why), Ticket.browse(), why
        fp = _fingerprint(ticket)
        if Ticket.search([('fingerprint', '=', fp)], limit=1):
            return _('%s: already stored.') % name, Ticket.browse(), ''
        body, seller_vat, company_vat = Ticket._vat_for_ticket(ticket, self.env.company)
        vals = Ticket._document_vals(ticket, body, bool(company_vat), fp)
        vals.update({
            'issuer_vat': seller_vat or False,
            'company_vat': company_vat or False,
            'sent_at': fields.Datetime.now(),
            'sender_id': self.env.uid,
            'spender_id': self.env.uid,
        })
        rec = Ticket.create(vals)
        rec.write({'scan_no': rec.id})
        rec._publish()
        self.env['ir.attachment'].sudo().create({
            'name': name,
            'raw': raw,
            'mimetype': mimetype,
            'res_model': rec._name,
            'res_id': rec.id,
        })
        rec._scan_witness()
        if route == 'text':
            return _('%s: created from its text.') % name, rec, ''
        if route == 'picture':
            return _('%s: created from the picture.') % name, rec, ''
        return _('%s: created from its page pictures.') % name, rec, ''

    def _scan_unread_file(self, att, why):
        """A file that could not be read stays in Scans, handed in by whoever used this tool.

        A witness: if Scans fails, the tool goes on.
        """
        try:
            with self.env.cr.savepoint():
                raw = bytes(att.raw or b'')
                mimetype = att.mimetype or guess_mimetype(raw)
                scan = self.env['scan.document']._scan_receive(
                    'bill.ticket', [(att.name or 'invoice', raw, mimetype)],
                    door=_('File import'), user=self.env.user,
                )
                scan._scan_failed(why)
        except Exception:
            _logger.warning('pns_bills: unread file %s not written in Scans', att.name, exc_info=True)

    def _step(self):
        """Read the next file. False when none is left."""
        self.ensure_one()
        att = self.pdf_ids[:1]
        if not att:
            self.write({'state': 'done', 'pending': 0})
            return False
        try:
            with self.env.cr.savepoint():
                line, rec, why = self._take_pdf(att)
        except Exception:
            _logger.exception('Billable from file %s failed', att.name)
            why = _('unexpected error')
            line, rec = _('%s: not read (%s).') % (att.name, why), None
        if why:
            self._scan_unread_file(att, why)
        result = '\n'.join(part for part in (self.result, line) if part)
        vals = {'result': result, 'pending': len(self.pdf_ids) - 1}
        if rec:
            vals['created_ids'] = [(4, rec.id)]
            vals['made'] = self.made + 1
        att.unlink()
        self.write(vals)
        return True

    def action_create_from_pdf(self):
        """Start reading in the background. The wizard shows each file as it ends."""
        self.ensure_one()
        if not self.pdf_ids:
            raise UserError(_('Add at least one PDF or picture.'))
        foreign = self.pdf_ids.filtered(
            lambda att: att.create_uid != self.env.user
            or att.res_model not in (False, self._name)
            or att.res_id not in (0, self.id)
        )
        if foreign:
            raise UserError(_('Only the files you added here can be read.'))
        check_access(self.pdf_ids, 'read')
        if self.state == 'running':
            return self._reopen()
        self.write({
            'state': 'running',
            'pending': len(self.pdf_ids),
            'total': len(self.pdf_ids),
            'made': 0,
        })
        from odoo.addons.pns_secretary.utils.thread_env import env_manage, is_test_mode, registry_of

        if is_test_mode(self.env):
            while self._step():
                pass
            return self._reopen()
        self.env.cr.commit()
        rid = self.id
        dbname = self.env.cr.dbname
        uid = self.env.uid
        context = dict(self.env.context)

        def _runner():
            try:
                threading.current_thread().dbname = dbname
            except Exception:
                pass
            more = True
            while more:
                try:
                    with env_manage():
                        with registry_of(dbname).cursor() as cr:
                            env = api.Environment(cr, uid, context)
                            wizard = env['bill.ticket.tools'].browse(rid).exists()
                            more = bool(wizard) and wizard._step()
                            cr.commit()
                except Exception:
                    _logger.exception('Billable tools %s crashed', rid)
                    more = False
                    try:
                        with registry_of(dbname).cursor() as cr:
                            env = api.Environment(cr, uid, context)
                            env['bill.ticket.tools'].browse(rid).exists().write(
                                {'state': 'done'},
                            )
                    except Exception:
                        _logger.exception('Billable tools %s could not close', rid)

        threading.Thread(
            target=_runner, name='bills-pdf-%s' % rid, daemon=True,
        ).start()
        return self._reopen()

    def action_show_created(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'pns_bills.action_bill_ticket',
        )
        action['domain'] = [('id', 'in', self.created_ids.ids)]
        action['target'] = 'current'
        return action


class BillTicketReread(models.TransientModel):
    """The Action-menu read: a window with the same moving bar as a PDF."""
    _name = 'bill.ticket.reread'
    _description = 'Read billables again'

    ticket_ids = fields.Many2many('bill.ticket', string='Tickets')
    state = fields.Selection(
        [('running', 'Reading'), ('done', 'Done')],
        default='running', readonly=True,
    )
    pending = fields.Integer(readonly=True)
    total = fields.Integer(readonly=True)
    made = fields.Integer(readonly=True)
    result = fields.Text(string='Result', readonly=True)
    result_html = fields.Html(
        compute='_compute_result_html', sanitize=False,
    )

    def _compute_result_html(self):
        """The blue box. The progress widget stays blank once it is already done."""
        from html import escape

        for rec in self:
            if rec.state != 'done':
                rec.result_html = False
                continue
            lines = [
                line.strip() for line in (rec.result or '').split('\n') if line.strip()
            ]
            if not lines:
                lines = [_('Re-read %s.') % (rec.made or 0)]
            failed = (rec.total or 0) > (rec.made or 0)
            title = escape(lines[0])
            rest = ''.join('<li>%s</li>' % escape(line) for line in lines[1:])
            listing = ('<ul class="mb-0 mt-2">%s</ul>' % rest) if rest else ''
            rec.result_html = (
                '<div class="alert %s mb-0" role="status">'
                '<i class="fa %s mr-2" aria-hidden="true"></i>'
                '<strong>%s</strong>%s</div>'
            ) % (
                'alert-warning' if failed else 'alert-info',
                'fa-exclamation-triangle' if failed else 'fa-check-circle',
                title,
                listing,
            )

    def _reopen(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _('Read again'),
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

    def _step(self):
        """Read the next photo. False when none is left."""
        self.ensure_one()
        rec = self.ticket_ids[:1]
        if not rec:
            self.write({'state': 'done', 'pending': 0})
            return False
        old = (rec.kind or '').strip()
        line = ''
        extra = ''
        try:
            with self.env.cr.savepoint():
                line, extra = rec._reread_photo()
        except Exception as exc:
            _logger.exception('Reread of ticket %s failed', rec.id)
            detail = str(exc).strip().splitlines()
            why = detail[0][:180] if detail else _('unexpected error')
            rec._scan_not_read(why)
            line = _('%s was not read (%s).') % (rec._label(), why)
        left = self.ticket_ids - rec
        note = ''
        vals = {
            'ticket_ids': [(6, 0, left.ids)],
            'pending': len(left),
        }
        if not line:
            vals['made'] = self.made + 1
            new = (rec.kind or '').strip()
            if old and new and old != new:
                note = _('%s %s is now %s.') % (old, rec.id, new)
            if extra:
                note = '\n'.join(bit for bit in (note, extra) if bit)
        if not left:
            done = vals.get('made', self.made)
            failed = (self.total or 0) - done
            summary = []
            if done:
                summary.append(_('Re-read %s.') % done)
            if failed:
                summary.append(_('Not read: %s.') % failed)
            note = '\n'.join(bit for bit in (note, ' '.join(summary)) if bit)
            vals['state'] = 'done'
        vals['result'] = '\n'.join(part for part in (self.result, line, note) if part)
        self.write(vals)
        return bool(left)

    def action_start(self):
        """Show the window, then read in the background."""
        self.ensure_one()
        count = len(self.ticket_ids)
        self.write({'state': 'running', 'pending': count, 'total': count, 'made': 0})
        from odoo.addons.pns_secretary.utils.thread_env import env_manage, is_test_mode, registry_of

        if is_test_mode(self.env):
            while self._step():
                pass
            return self._reopen()
        self.env.cr.commit()
        rid = self.id
        dbname = self.env.cr.dbname
        uid = self.env.uid
        context = dict(self.env.context)

        def _runner():
            try:
                threading.current_thread().dbname = dbname
            except Exception:
                pass
            more = True
            while more:
                try:
                    with env_manage():
                        with registry_of(dbname).cursor() as cr:
                            env = api.Environment(cr, uid, context)
                            wizard = env['bill.ticket.reread'].browse(rid).exists()
                            more = bool(wizard) and wizard._step()
                            cr.commit()
                except Exception:
                    _logger.exception('Reread %s crashed', rid)
                    more = False
                    try:
                        with registry_of(dbname).cursor() as cr:
                            env = api.Environment(cr, uid, context)
                            env['bill.ticket.reread'].browse(rid).exists().write(
                                {'state': 'done'},
                            )
                    except Exception:
                        _logger.exception('Reread %s could not close', rid)

        threading.Thread(
            target=_runner, name='bills-reread-%s' % rid, daemon=True,
        ).start()
        return self._reopen()

    def action_close(self):
        """Leave the summary and show the list with the new reading."""
        return {'type': 'ir.actions.client', 'tag': 'reload'}


class BillTicketLink(models.TransientModel):
    """The green box after Link payments: how many, and which."""
    _name = 'bill.ticket.link'
    _description = 'Linked payments'

    state = fields.Selection(
        [('done', 'Done')], default='done', readonly=True,
    )
    pending = fields.Integer(readonly=True)
    total = fields.Integer(readonly=True)
    made = fields.Integer(readonly=True)
    detail = fields.Text(readonly=True)
    result_html = fields.Html(
        compute='_compute_result_html', sanitize=False,
    )

    def _compute_result_html(self):
        """The green box. The progress widget stays blank once it is already done."""
        from html import escape

        for rec in self:
            lines = [
                line.strip() for line in (rec.detail or '').split('\n') if line.strip()
            ]
            if not rec.made:
                title = escape(lines[0] if lines else _('No payment match found.'))
                listing = ''
            else:
                title = escape(_('%s payments linked.') % rec.made)
                items = ''.join('<li>%s</li>' % escape(line) for line in lines)
                listing = ('<ul class="mb-0 mt-2">%s</ul>' % items) if items else ''
            rec.result_html = (
                '<div class="alert alert-success mb-0" role="status">'
                '<i class="fa fa-check-circle mr-2" aria-hidden="true"></i>'
                '<strong>%s</strong>%s</div>'
            ) % (title, listing)

    def _open(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _('Linked payments'),
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

    def action_close(self):
        """Leave the summary and show the list without the payment row."""
        return {'type': 'ir.actions.client', 'tag': 'reload'}


class BillTicketSpender(models.TransientModel):
    _name = 'bill.ticket.spender'
    _description = 'Who paid for these tickets'

    ticket_ids = fields.Many2many('bill.ticket', string='Tickets')
    # Empty until the person picks one: the wizard is created before the choice.
    spender_id = fields.Many2one('res.users', string='Spent by')

    def action_confirm(self):
        """Who paid. Who scanned (sender) stays as it was."""
        self.ensure_one()
        spender = self.spender_id
        if not spender or spender.share:
            raise UserError(_('Choose who paid.'))
        self.ticket_ids.write({'spender_id': spender.id})
        return {'type': 'ir.actions.act_window_close'}


class BillTicketVendor(models.TransientModel):
    _name = 'bill.ticket.vendor'
    _description = 'New vendor for a ticket'

    ticket_id = fields.Many2one('bill.ticket', required=True)
    name = fields.Char(string='Name', required=True)
    vat = fields.Char(string='Tax ID')
    street = fields.Char(string='Street')
    zip = fields.Char(string='ZIP')
    city = fields.Char(string='City')
    state_id = fields.Many2one('res.country.state', string='Province')
    country_id = fields.Many2one('res.country', string='Country')
    phone = fields.Char(string='Phone')
    email = fields.Char(string='Email')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        ticket = self.env['bill.ticket'].browse(
            self.env.context.get('active_id'),
        ).exists()
        if not ticket:
            return res
        res['ticket_id'] = ticket.id
        res['vat'] = ticket.issuer_vat or ''
        names = ticket._trade_names()
        res['name'] = names[0] if names else (ticket.issuer_name or '')
        read = ticket._stored_fields()

        def printed(key):
            value = read.get(key)
            return str(value).strip() if isinstance(value, (str, int, float)) else ''

        res['street'] = printed('direccion')
        res['zip'] = printed('cp')
        res['city'] = printed('ciudad')
        res['phone'] = printed('telefono')
        res['email'] = printed('email')
        country = self.env.company.country_id
        if country:
            res['country_id'] = country.id
        province = printed('provincia')
        if province and country:
            state = self.env['res.country.state'].search([
                ('country_id', '=', country.id),
                ('name', '=ilike', province),
            ], limit=2)
            if len(state) == 1:
                res['state_id'] = state.id
        return res

    def action_confirm(self):
        """Create the contact, keep it on the ticket, then ask the account."""
        self.ensure_one()
        name = (self.name or '').strip()
        if not name:
            raise UserError(_('The vendor needs a name.'))
        ticket = self.ticket_id
        vat = (self.vat or '').strip()
        company_vat = _vat_key(self.env.company.vat or '')
        if vat and _vat_key(vat) == company_vat:
            raise UserError(_('That tax id belongs to this company.'))
        Partner = self.env['res.partner']
        found = _partners_by_vat(Partner, vat) if vat else Partner.browse()
        if len(found) > 1:
            raise UserError(_(
                'More than one contact has this VAT. '
                'Choose the vendor on the bill.'
            ))
        if len(found) == 1:
            partner = found
        else:
            vals = {
                'name': name,
                'company_type': 'company',
                'supplier_rank': 1,
            }
            if vat:
                vals['vat'] = vat
            for key in ('street', 'zip', 'city', 'phone', 'email'):
                value = (self[key] or '').strip()
                if value:
                    vals[key] = value
            if self.state_id:
                vals['state_id'] = self.state_id.id
            if self.country_id:
                vals['country_id'] = self.country_id.id
            partner = Partner.create(vals)
        ticket.vendor_id = partner.id
        return ticket._open_expense_account()


class BillTicketBill(models.TransientModel):
    _name = 'bill.ticket.bill'
    _description = 'Expense account for a ticket bill'

    ticket_ids = fields.Many2many('bill.ticket', string='Tickets')
    code_prefix = fields.Char()
    # Empty until the person picks one. An account already chosen got
    # billed without a look and was corrected on the bill afterwards.
    account_id = fields.Many2one('account.account', string='Expense account')
    recent_ids = fields.One2many(
        'bill.ticket.bill.recent', 'bill_id', string='Recent',
    )
    # The radio's domain needs this wizard's id as a plain value in every
    # series.
    bill_ref = fields.Integer()
    recent_pick = fields.Many2one(
        'bill.ticket.bill.recent', string='Recent',
        domain="[('bill_id', '=', bill_ref)]",
    )

    @api.onchange('recent_pick')
    def _onchange_recent_pick(self):
        if self.recent_pick:
            self.account_id = self.recent_pick.account_id

    @api.onchange('account_id')
    def _onchange_account_id(self):
        if self.recent_pick and self.recent_pick.account_id != self.account_id:
            self.recent_pick = False

    def _used_lines(self):
        """``(account id, bill id)`` of this company's ticket bills, newest bill first.

        The account is the one left on the bill line, so a correction made
        on the bill counts. A cancelled bill does not. Whoever billed it,
        the chart is the company's.
        """
        moves = self.env['account.move'].search([
            ('bill_from_ticket', '=', True),
            ('company_id', '=', self.env.company.id),
            ('state', '!=', 'cancel'),
        ], order='id desc', limit=200)
        used = []
        for move in moves:
            for line in move.invoice_line_ids:
                if line.account_id:
                    used.append((line.account_id.id, move.id))
        return used

    def _recent_id_list(self):
        """The accounts the ticket bills ended with, newest first, within the limit."""
        allowed = set(self._expense_accounts().ids)
        ids = []
        for account_id, _move_id in self._used_lines():
            if account_id in ids or account_id not in allowed:
                continue
            ids.append(account_id)
        return ids[:self._recent_limit()]

    def _recent_limit(self):
        from ..utils.expense_account import recent_account_limit
        return recent_account_limit(self.env)

    def _recent_accounts(self):
        """Used accounts, in chart code order. Not last-used first."""
        accounts = self.env['account.account'].browse(
            self._recent_id_list(),
        ).exists()
        return accounts.sorted(key=lambda account: account.code or '')

    def _fill_recent(self):
        self.ensure_one()
        self.recent_ids.unlink()
        self.bill_ref = self.id
        Recent = self.env['bill.ticket.bill.recent']
        for seq, account in enumerate(self._recent_accounts()):
            Recent.create({
                'bill_id': self.id,
                'account_id': account.id,
                'name': account.display_name,
                'sequence': seq,
            })

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        from ..utils.expense_account import (
            expense_account_prefix,
        )
        prefix = expense_account_prefix(self.env)
        res['code_prefix'] = (prefix + '%') if prefix else '%'
        return res

    @api.model
    def _expense_accounts(self):
        """Accounts the picker may offer. A prefix, if set, narrows the code."""
        from ..utils.expense_account import (
            expense_account_prefix,
        )
        prefix = expense_account_prefix(self.env)
        domain = [('code', '=like', (prefix + '%') if prefix else '%')]
        return self.env['account.account'].search(domain)

    def action_confirm(self):
        self.ensure_one()
        if not self.account_id:
            raise UserError(_('Choose an expense account.'))
        if self.account_id not in self._expense_accounts():
            raise UserError(_('Choose an expense account.'))
        return self.ticket_ids._make_bill(self.account_id)


class BillTicketBillRecent(models.TransientModel):
    """One option of Recent. Its name is the account as the picker shows it."""
    _name = 'bill.ticket.bill.recent'
    _description = 'Recently used expense account'
    _order = 'code, id'
    _rec_name = 'name'

    bill_id = fields.Many2one(
        'bill.ticket.bill', required=True, ondelete='cascade',
    )
    sequence = fields.Integer()
    account_id = fields.Many2one(
        'account.account', string='Expense account', required=True,
    )
    name = fields.Char(string='Expense account')
    code = fields.Char(related='account_id.code', store=True)
