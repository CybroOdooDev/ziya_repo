from odoo import _, api, fields, models

from ..models.utils import reload_notification


class CreditApprovalRequestWizard(models.TransientModel):
    _name = 'sale.credit.approval.request.wizard'
    _description = 'Submit Sales Order for Credit Limit Approval'

    order_id = fields.Many2one('sale.order', required=True, readonly=True)
    partner_id = fields.Many2one(
        related='order_id.partner_id.commercial_partner_id', string="Customer")
    currency_id = fields.Many2one(related='order_id.company_id.currency_id')
    credit_limit = fields.Monetary(compute='_compute_amounts')
    receivable = fields.Monetary(compute='_compute_amounts')
    order_amount = fields.Monetary(compute='_compute_amounts')
    excess = fields.Monetary(compute='_compute_amounts')
    level_id = fields.Many2one(
        'sale.credit.approval.level', string="Required Level",
        compute='_compute_amounts')
    reason = fields.Text(
        string="Justification", required=True,
        help="Explain to the approvers why the limit should be overridden.")

    @api.depends('order_id')
    def _compute_amounts(self):
        for wiz in self:
            wiz.credit_limit = wiz.receivable = wiz.order_amount = wiz.excess = 0.0
            wiz.level_id = False
            if not wiz.order_id:
                continue
            _exceeded, receivable, order_amount, limit = \
                wiz.order_id._strict_credit_exceeded()
            wiz.credit_limit = limit
            wiz.receivable = receivable
            wiz.order_amount = order_amount
            wiz.excess = max(receivable + order_amount - limit, 0.0)
            levels = self.env['sale.credit.approval.level']._get_eligible_levels(
                wiz.order_id.company_id, wiz.excess)
            wiz.level_id = levels[:1]

    def action_submit(self):
        self.ensure_one()
        request = self.order_id._create_credit_approval_request(self.reason)
        return reload_notification(
            _("Sent for approval"),
            _("Request %s was sent. The approvers have been notified.",
              request.name))
