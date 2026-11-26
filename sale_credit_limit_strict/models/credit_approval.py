from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_amount


class SaleCreditApproval(models.Model):
    _name = 'sale.credit.approval'
    _description = 'Credit Limit Approval Request'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char(readonly=True, copy=False, default=lambda self: _('New'))
    order_id = fields.Many2one(
        'sale.order', string="Sales Order", required=True, readonly=True,
        ondelete='cascade', index=True)
    partner_id = fields.Many2one(
        'res.partner', string="Customer", required=True, readonly=True)
    company_id = fields.Many2one(
        related='order_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    requested_by = fields.Many2one(
        'res.users', readonly=True, default=lambda self: self.env.user)
    reason = fields.Text(readonly=True)

    # Snapshot at request time (company currency)
    credit_limit = fields.Monetary(readonly=True)
    receivable = fields.Monetary(readonly=True)
    order_amount = fields.Monetary(readonly=True)
    excess = fields.Monetary(
        readonly=True, help="Amount above the credit limit.")

    level_id = fields.Many2one(
        'sale.credit.approval.level', string="Required Level", readonly=True)
    approver_ids = fields.Many2many(
        'res.users', 'sale_credit_approval_approver_rel',
        'approval_id', 'user_id', string="Eligible Approvers", readonly=True)

    state = fields.Selection([
        ('pending', "Pending"),
        ('approved', "Approved"),
        ('rejected', "Rejected"),
        ('cancelled', "Cancelled"),
    ], default='pending', required=True, readonly=True, tracking=True,
        index=True)
    decided_by = fields.Many2one('res.users', readonly=True)
    decision_date = fields.Datetime(readonly=True)
    decision_note = fields.Text(readonly=True)

    can_decide = fields.Boolean(compute='_compute_can_decide')

    # ------------------------------------------------------------------
    @api.depends('state', 'approver_ids')
    @api.depends_context('uid')
    def _compute_can_decide(self):
        for request in self:
            request.can_decide = (
                request.state == 'pending'
                and self.env.user in request.approver_ids)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = (
                    self.env['ir.sequence'].next_by_code('sale.credit.approval')
                    or _('New'))
        return super().create(vals_list)

    # ------------------------------------------------------------------
    # Notifications
    # ------------------------------------------------------------------
    def _order_link(self):
        self.ensure_one()
        return Markup(
            '<a href="#" data-oe-model="sale.order" data-oe-id="%s">%s</a>'
        ) % (self.order_id.id, self.order_id.name)

    def _notify_approvers(self):
        """Inbox notification + a To-Do activity for every eligible approver
        (the requester is never in the list)."""
        self.ensure_one()
        cur = self.currency_id
        body = Markup(_(
            "<p><b>%(user)s</b> asks for approval to override the credit "
            "limit of <b>%(partner)s</b> on order %(order)s.</p>"
            "<p>Excess over the limit: <b>%(excess)s</b></p>"
            "<p>Reason: %(reason)s</p>"
        )) % {
            'user': self.requested_by.name,
            'partner': self.partner_id.name,
            'order': self._order_link(),
            'excess': format_amount(self.env, self.excess, cur),
            'reason': self.reason or '-',
        }
        self.message_post(
            body=body,
            subject=_("Credit limit approval needed: %s", self.order_id.name),
            partner_ids=self.approver_ids.partner_id.ids,
            subtype_xmlid='mail.mt_note',
        )
        for user in self.approver_ids:
            self.activity_schedule(
                'mail.mail_activity_data_todo',
                summary=_("Credit limit approval: %s", self.order_id.name),
                note=_("%(user)s requests an override of the credit limit of "
                       "%(partner)s.",
                       user=self.requested_by.name,
                       partner=self.partner_id.name),
                user_id=user.id,
            )

    # ------------------------------------------------------------------
    # Decisions
    # ------------------------------------------------------------------
    def action_approve(self):
        return self._open_decision_wizard('approved')

    def action_reject(self):
        return self._open_decision_wizard('rejected')

    def _open_decision_wizard(self, decision):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Approve") if decision == 'approved' else _("Reject"),
            'res_model': 'sale.credit.approval.decision.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_approval_id': self.id,
                'default_decision': decision,
            },
        }

    def _decide(self, decision, note):
        self.ensure_one()
        if not self.can_decide:
            raise UserError(_(
                "You are not allowed to decide this request (it is either "
                "not pending, or you are not one of its approvers)."))
        if decision == 'rejected' and not (note or '').strip():
            raise UserError(_("Please give a reason for rejecting."))

        request = self.sudo()
        request.write({
            'state': decision,
            'decided_by': self.env.user.id,
            'decision_date': fields.Datetime.now(),
            'decision_note': note,
        })
        request.activity_feedback(
            ['mail.mail_activity_data_todo'], feedback=note or '')

        approved = decision == 'approved'
        body = Markup(
            _("Credit limit override %(verdict)s by <b>%(user)s</b> for "
              "order %(order)s.<br/>%(note)s")
        ) % {
            'verdict': _("approved") if approved else _("rejected"),
            'user': self.env.user.name,
            'order': request._order_link(),
            'note': note or '',
        }
        if approved:
            body += Markup(" ") + _("The order can now be confirmed.")
        # tell the requester (inbox) and keep an audit trail on the order
        request.message_post(
            body=body,
            partner_ids=request.requested_by.partner_id.ids,
            subtype_xmlid='mail.mt_note')
        request.order_id.message_post(body=body, subtype_xmlid='mail.mt_note')

    def _cancel(self, note=None):
        pending = self.filtered(lambda r: r.state == 'pending')
        pending.sudo().write({'state': 'cancelled'})
        pending.sudo().activity_unlink(['mail.mail_activity_data_todo'])
