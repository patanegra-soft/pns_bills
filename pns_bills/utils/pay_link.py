# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""Pair a card-terminal slip with the expense it paid.

One paper is the terminal slip (``pago``). The other is the establishment.
Same cents and same day come first. A paper whose date cannot be read
uses the day its photo arrived (``scan_day``). The same tax id does not
link by itself, and a different one stops the pair. The place is the same
tax id, the same printed name, or a later yes from the decision provider
when both papers print a name. Otherwise two capture pins within 50 m are
the same doorway. Two clocks further apart than the minutes set in Settings
(three hours by default, either way: a restaurant prints the bill and is
paid later) are a different payment. Two candidates is no pair. A person
who points one slip at one expense only needs the same cents
(:func:`same_total`).
"""
import math
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from odoo.addons.pns_secretary.utils.capture_read import printed_day

ICP_PAY_MINUTES = 'pns_bills.pay_link_minutes'
NEAR_MINUTES = 180
NEAR_METERS = 50


def pay_minutes(env):
    """The minutes a slip and its expense may be apart. Empty or below one stays at three hours."""
    raw = env['ir.config_parameter'].sudo().get_param(ICP_PAY_MINUTES)
    try:
        number = int(raw)
    except (TypeError, ValueError):
        return NEAR_MINUTES
    return number if number >= 1 else NEAR_MINUTES


def same_total(pay, ticket):
    """True when both papers print the same cents.

    A person already pointed this slip at this expense. The day and the
    place are not this. A total that cannot be read is no.
    """
    if not isinstance(pay, dict) or not isinstance(ticket, dict):
        return False
    paid = cents(pay.get('total'))
    owed = cents(ticket.get('total'))
    return paid is not None and paid == owed


def cents(value):
    """Whole cents, half-up. None when it is not an amount."""
    if value is None or value is False:
        return None
    text = str(value).strip().replace(' ', '').replace("'", '')
    if not text:
        return None
    if ',' in text and '.' in text:
        if text.rfind(',') > text.rfind('.'):
            text = text.replace('.', '').replace(',', '.')
        else:
            text = text.replace(',', '')
    elif ',' in text:
        text = text.replace(',', '.')
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return None
    return int((amount * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def day(value, months=None):
    """``YYYY-MM-DD``, or empty when the date cannot be read."""
    found = printed_day(value, months)
    return found.isoformat() if found else ''


def paper_day(fields, months=None):
    """The printed day, or the day the photo arrived when it cannot be read."""
    return day(fields.get('fecha'), months) or day(fields.get('scan_day'))


def minute_of(value):
    """Minutes from midnight, or None when there is no clock time."""
    text = str(value or '').strip().replace('.', ':')
    if not text:
        return None
    parts = text.split(':')
    if len(parts) < 2:
        return None
    if not (parts[0].isdigit() and parts[1].isdigit()):
        return None
    hour = int(parts[0])
    minute = int(parts[1])
    if hour > 23 or minute > 59:
        return None
    return hour * 60 + minute


def tax_id(fields):
    """The establishment tax id printed on this paper, or empty."""
    if not isinstance(fields, dict):
        return ''
    for key in ('nif', 'vat', 'cif'):
        raw = re.sub(r'[^0-9A-Za-z]', '', str(fields.get(key) or '')).upper()
        if raw.startswith('ES') and len(raw) > 2:
            raw = raw[2:]
        if raw:
            return raw
    return ''


def _masked(text):
    """A card mask is not an establishment name."""
    raw = ''.join(str(text or '').split())
    if not raw or not any(ch in '*•xX' for ch in raw):
        return False
    return all(ch.isdigit() or ch in '*•xX' for ch in raw)


def place_name(fields):
    """The establishment name as printed, or empty. Order is kept.

    A payment slip often has no issuer line. The shop is on the address
    line (``PLAZA 3``) or, when that is empty, on ``comercio``. A masked
    comercio (``*****1234``) is a terminal code, not a name. A line that is
    the same text as ``banco`` is the bank, not the shop.
    """
    if not isinstance(fields, dict):
        return ''
    bank = ' '.join(str(fields.get('banco') or '').split()).casefold()
    for key in ('emisor', 'direccion', 'comercio'):
        text = fields.get(key) or ''
        if _masked(text):
            continue
        name = ' '.join(str(text).split()).casefold()
        if name and name != bank:
            return name
    return ''


def _money_and_day(pay, ticket, months=None):
    paid = cents(pay.get('total'))
    owed = cents(ticket.get('total'))
    if paid is None or paid != owed:
        return False
    paid_on = paper_day(pay, months)
    return bool(paid_on) and paid_on == paper_day(ticket, months)


def hours_block(pay, ticket, minutes=NEAR_MINUTES):
    """True when both clocks exist and are more than ``minutes`` apart, either way."""
    paid_at = minute_of(pay.get('hora'))
    owed_at = minute_of(ticket.get('hora'))
    if paid_at is None or owed_at is None:
        return False
    return abs(paid_at - owed_at) > minutes


def consider(pay, ticket, months=None, minutes=NEAR_MINUTES):
    """``no``, ``yes`` or ``ask``.

    ``ask`` means the place is not settled yet: the caller asks the
    decision provider, then :func:`finish` with that answer.
    """
    if (pay or {}).get('kind') != 'pago':
        return 'no'
    if not (ticket or {}).get('kind') or ticket.get('kind') == 'pago':
        return 'no'
    if not _money_and_day(pay, ticket, months):
        return 'no'
    pay_id = tax_id(pay)
    owe_id = tax_id(ticket)
    if pay_id and owe_id and pay_id != owe_id:
        return 'no'
    same_id = bool(pay_id and owe_id and pay_id == owe_id)
    pay_name = place_name(pay)
    owe_name = place_name(ticket)
    same_name = bool(pay_name and pay_name == owe_name)
    if not same_id and not same_name:
        return 'ask'
    if hours_block(pay, ticket, minutes):
        return 'no'
    return 'yes'


def _ll(fields):
    """``(lat, lng)`` of the capture pin, or nothing."""
    if not isinstance(fields, dict):
        return None
    try:
        lat = float(fields.get('lat'))
        lng = float(fields.get('lng'))
    except (TypeError, ValueError):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        return None
    return lat, lng


def meters_apart(lat1, lng1, lat2, lng2):
    """Distance in metres. The pins are the phone's, not the printed address."""
    radius = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = (
        math.sin(dp / 2.0) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    )
    return 2.0 * radius * math.asin(math.sqrt(a))


def near_place(pay, ticket, limit=NEAR_METERS):
    """True when both photos were taken within ``limit`` metres."""
    a = _ll(pay)
    b = _ll(ticket)
    if not a or not b:
        return False
    return meters_apart(a[0], a[1], b[0], b[1]) <= limit


def finish(pay, ticket, place_yes, minutes=NEAR_MINUTES):
    """After the decision provider: ``yes`` or ``no``. A far clock still stops."""
    if not place_yes:
        return 'no'
    if hours_block(pay, ticket, minutes):
        return 'no'
    return 'yes'


def chosen_links(rows, ask, months=None, minutes=NEAR_MINUTES):
    """``(slip id, expense id)`` pairs. ``ask(slip, expense)`` is the decision.

    A row is ``{id, kind, fields}``. ``fields`` carries the reading.
    ``months`` reads a month written as a word (``capture_read.month_words``).
    ``minutes`` is how far apart the two clocks may be (:func:`pay_minutes`).
    """
    pays = []
    tickets = []
    for row in rows or []:
        kind = row.get('kind') or ''
        if kind == 'pago':
            pays.append(row)
        elif kind:
            tickets.append(row)
    found = []
    for pay in pays:
        slip = dict(pay.get('fields') or {})
        slip['kind'] = 'pago'
        for ticket in tickets:
            expense = dict(ticket.get('fields') or {})
            expense['kind'] = ticket.get('kind') or ''
            step = consider(slip, expense, months, minutes)
            if step == 'ask':
                sure = False
                if place_name(slip) and place_name(expense):
                    try:
                        sure = bool(ask(slip, expense))
                    except Exception:
                        sure = False
                if not sure and near_place(slip, expense):
                    sure = True
                step = finish(slip, expense, sure, minutes)
            if step == 'yes':
                found.append((pay.get('id'), ticket.get('id')))
    return unique_links(found)


def unique_links(pairs):
    """Keep a pair only when that slip and that ticket each appear once."""
    pays = {}
    tickets = {}
    for pay_id, ticket_id in pairs:
        pays[pay_id] = pays.get(pay_id, 0) + 1
        tickets[ticket_id] = tickets.get(ticket_id, 0) + 1
    return [
        (pay_id, ticket_id)
        for pay_id, ticket_id in pairs
        if pays[pay_id] == 1 and tickets[ticket_id] == 1
    ]
