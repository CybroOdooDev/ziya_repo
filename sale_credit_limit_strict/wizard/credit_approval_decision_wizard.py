from odoo import _, fields, models

from ..models.utils import reload_notification


class CreditApprovalDecisionWizard(models.TransientModel):
    _name = 'sale.credit.approval.decision.wizard'
    _description = 'Approve / Reject Credit Limit Override'

    approval_id = fields.Many2one(
        'sale.credit.approval', required=True, readonly=True)
    decision = fields.Selection(
        [('approved', "Approve"), ('rejected', "Reject")],
        required=True, readonly=True)
    note = fields.Text(string="Comment")

    def action_submit(self):
        self.ensure_one()
        self.approval_id._decide(self.decision, self.note)
        return reload_notification(
            _("Done"),
            _("The request was approved.") if self.decision == 'approved'
            else _("The request was rejected."))
