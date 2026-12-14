# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (C) 2026 Patanegra Soft <https://patanegra.com>
"""Secretary's tickets come here. Secretary keeps its rows, read only, until a later version.

The import can run again: a ticket already here (``legacy_id``) is not copied twice.
Everything hanging from a ticket comes with it: its files, its messages with their
tracking, its followers, its activities and the day it was made.
"""
import logging

from odoo import api, models
from odoo.addons.pns_base.utils.compat import invalidate_recordset_fields

from ..utils.expense_account import ICP_EXPENSE_PREFIX, ICP_RECENT_LIMIT

_logger = logging.getLogger(__name__)

LEGACY_MODEL = 'secretary.ticket'
# Set once the phone's piles point at this model. Their old numbers are gone after that.
TAKEN_OVER = 'pns_bills.secretary_taken_over'
_LEGACY_SETTINGS = (
    ('pns_secretary.expense_account_prefix', ICP_EXPENSE_PREFIX),
    ('pns_secretary.recent_expense_accounts_limit', ICP_RECENT_LIMIT),
)
_LOG_COLUMNS = ('create_uid', 'create_date', 'write_uid', 'write_date')
_QUIET = {
    'tracking_disable': True,
    'mail_create_nolog': True,
    'mail_create_nosubscribe': True,
    'mail_notrack': True,
    'mail_activity_quick_update': True,
}
# Attachments of a field (the image, the PDF) are hidden from a plain search.
_EVERY_ATTACHMENT = ['|', ('res_field', '=', False), ('res_field', '!=', False)]


def _forget(model, names):
    """Drop cached values of a model after SQL wrote them (Odoo 14 to 20)."""
    if hasattr(model, 'invalidate_model'):
        model.invalidate_model(names)
    else:
        model.invalidate_cache(names)


class BillTicket(models.Model):
    _inherit = 'bill.ticket'

    @api.model
    def _legacy_model(self):
        if LEGACY_MODEL not in self.env:
            return None
        return self.env[LEGACY_MODEL].sudo().with_context(active_test=False)

    @api.model
    def _take_over_secretary(self):
        """Install and every ``-u``: import what is missing; the first time, take the phone over.

        Waits while Secretary still files the phone's tickets itself: its piles
        would keep numbers of the old table.
        """
        Old = self._legacy_model()
        if Old is not None and getattr(type(Old), '_secretary_capture_code', None):
            _logger.warning('pns_bills: Secretary still takes the tickets; update it first')
            return {}
        report = self._import_legacy()
        icp = self.env['ir.config_parameter'].sudo()
        if icp.get_param(TAKEN_OVER):
            return report
        if Old is not None:
            self._legacy_piles()
            self._legacy_bills()
        for old_key, new_key in _LEGACY_SETTINGS:
            old_value = icp.get_param(old_key)
            if old_value not in (None, False, '') and not icp.get_param(new_key):
                icp.set_param(new_key, old_value)
        icp.set_param(TAKEN_OVER, '1')
        return report

    @api.model
    def _legacy_piles(self):
        """A ticket photo on the phone names its billable by number: the new one now."""
        cr = self.env.cr
        cr.execute(
            'SELECT legacy_id, id FROM %s WHERE legacy_id IS NOT NULL AND legacy_id != 0'
            % self._table,
        )
        pairs = cr.fetchall()
        if not pairs or 'secretary.scan.batch.line' not in self.env:
            return
        Line = self.env['secretary.scan.batch.line']
        Batch = self.env['secretary.scan.batch']
        cr.execute(
            'UPDATE {line} AS line SET track_id = moved.new_id '
            'FROM (SELECT unnest(%s) AS old_id, unnest(%s) AS new_id) AS moved, '
            '{batch} AS batch '
            'WHERE line.batch_id = batch.id AND batch.capture_kind = %s '
            'AND line.track_id = moved.old_id'.format(line=Line._table, batch=Batch._table),
            ([old for old, _new in pairs], [new for _old, new in pairs], self._secretary_capture_code),
        )
        _logger.info('pns_bills: %s photo lines now point at billables', cr.rowcount)
        _forget(Line, ['track_id'])

    @api.model
    def _legacy_bills(self):
        """Bills Secretary marked as born from a ticket keep the mark here."""
        cr = self.env.cr
        cr.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'account_move' AND column_name = 'secretary_from_ticket'"
        )
        if not cr.fetchone():
            return
        cr.execute(
            'UPDATE account_move SET bill_from_ticket = TRUE '
            'WHERE secretary_from_ticket IS TRUE AND bill_from_ticket IS NOT TRUE'
        )
        _forget(self.env['account.move'], ['bill_from_ticket'])

    @api.model
    def _legacy_fields(self, Old):
        """What a ticket keeps that this model keeps too. The files come apart, as files."""
        names = []
        for name, field in Old._fields.items():
            mine = self._fields.get(name)
            if (mine is None or not field.store or field.compute or field.related
                    or name == 'id' or name in _LOG_COLUMNS
                    or name.startswith(('message_', 'activity_'))
                    or field.type == 'one2many'
                    or (field.type == 'binary' and field.attachment)
                    or mine.type != field.type):
                continue
            names.append(name)
        return names

    @api.model
    def _legacy_values(self, old, names):
        vals = {}
        for name in names:
            value = old[name]
            kind = old._fields[name].type
            if kind == 'many2one':
                value = value.id
            elif kind == 'many2many':
                value = [(6, 0, value.ids)]
            vals[name] = value
        return vals

    @api.model
    def _import_legacy(self):
        """Copy every Secretary ticket not here yet. Returns the count (``_legacy_check``)."""
        Old = self._legacy_model()
        if Old is None:
            return {}
        Bill = self.sudo().with_context(**_QUIET)
        done = set(Bill.search([('legacy_id', '!=', False)]).mapped('legacy_id'))
        names = self._legacy_fields(Old)
        made = 0
        for old in Old.search([], order='id'):
            if old.id in done:
                continue
            new = Bill.create(dict(self._legacy_values(old, names), legacy_id=old.id))
            Bill._legacy_hanging(old, new)
            self.env.cr.execute(
                'UPDATE %s SET create_uid = %%s, create_date = %%s, '
                'write_uid = %%s, write_date = %%s WHERE id = %%s' % Bill._table,
                (old.create_uid.id or None, old.create_date,
                 old.write_uid.id or None, old.write_date, new.id),
            )
            invalidate_recordset_fields(new, list(_LOG_COLUMNS))
            made += 1
        report = self._legacy_check()
        _logger.info('pns_bills: %s tickets imported from Secretary; count %s', made, report)
        return report

    @api.model
    def _legacy_hanging(self, old, new):
        """Files, messages, followers and activities of ``old`` onto ``new``."""
        env = self.env
        Att = env['ir.attachment'].sudo()
        copied = {}
        for att in Att.search([('res_model', '=', old._name), ('res_id', '=', old.id)]
                              + _EVERY_ATTACHMENT):
            copied[att.id] = att.copy({'res_model': new._name, 'res_id': new.id}).id

        Message = env['mail.message'].sudo()
        Tracking = env['mail.tracking.value'].sudo()
        Field = env['ir.model.fields'].sudo()
        messages = {}
        for msg in Message.search([('model', '=', old._name), ('res_id', '=', old.id)],
                                  order='id'):
            vals = {
                'model': new._name,
                'res_id': new.id,
                'attachment_ids': [(6, 0, [copied.get(att, att)
                                           for att in msg.attachment_ids.ids])],
            }
            if msg.parent_id:
                vals['parent_id'] = messages.get(msg.parent_id.id, msg.parent_id.id)
            twin = msg.copy(vals)
            messages[msg.id] = twin.id
            for track in msg.tracking_value_ids:
                moved = {'mail_message_id': twin.id}
                if 'field_id' in Tracking._fields and track.field_id:
                    mine = Field.search([('model', '=', new._name),
                                         ('name', '=', track.field_id.name)], limit=1)
                    if mine:
                        moved['field_id'] = mine.id
                track.copy(moved)

        for follower in env['mail.followers'].sudo().search([
                ('res_model', '=', old._name), ('res_id', '=', old.id)]):
            follower.copy({'res_model': new._name, 'res_id': new.id})

        Activity = env['mail.activity'].sudo().with_context(**_QUIET)
        activities = Activity.search([('res_model', '=', old._name), ('res_id', '=', old.id)])
        if activities:
            model_id = env['ir.model']._get_id(new._name)
            for activity in activities:
                activity.copy({'res_model_id': model_id, 'res_id': new.id})

    @api.model
    def _legacy_check(self):
        """Old against new, side by side. ``missing``: old tickets not here."""
        Old = self._legacy_model()
        if Old is None:
            return {}
        env = self.env
        old_rows = Old.search([])
        new_rows = self.sudo().with_context(active_test=False).search([('legacy_id', '!=', False)])

        def hanging(Model, field, rows, extra=()):
            return Model.sudo().search_count(
                [(field, '=', rows._name), ('res_id', 'in', rows.ids)] + list(extra))

        def both(Model, field, extra=()):
            return [hanging(env[Model], field, old_rows, extra),
                    hanging(env[Model], field, new_rows, extra)]

        missing = sorted(set(old_rows.ids) - set(new_rows.mapped('legacy_id')))
        report = {
            'tickets': [len(old_rows), len(new_rows)],
            'total': [round(sum(old_rows.mapped('amount_total')), 2),
                      round(sum(new_rows.mapped('amount_total')), 2)],
            'with_bill': [len(old_rows.filtered('move_id')), len(new_rows.filtered('move_id'))],
            'attachments': both('ir.attachment', 'res_model', _EVERY_ATTACHMENT),
            'messages': both('mail.message', 'model'),
            'followers': both('mail.followers', 'res_model'),
            'activities': both('mail.activity', 'res_model'),
            'missing': missing,
        }
        report['same'] = not missing and all(
            pair[0] == pair[1] for key, pair in report.items()
            if key not in ('missing', 'same'))
        return report
