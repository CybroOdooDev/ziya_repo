from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

APPROVER_GROUP = 'sale_credit_limit_strict.group_credit_limit_approver'


class SaleCreditApprovalLevel(models.Model):
    """One rung of the approval hierarchy.

    Levels are ordered by ``sequence`` (lowest = lowest authority).  A request
    is routed to the first level whose ``max_excess`` covers the amount by
    which the credit limit would be exceeded; members of that level **and of
    every higher level** can approve it.
    """
    _name = 'sale.credit.approval.level'
    _description = 'Credit Limit Approval Level'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    max_excess = fields.Monetary(
        string="Can Approve Excess Up To",
        currency_field='currency_id',
        help="Largest amount above the credit limit this level may approve "
             "(company currency). Leave 0 for no maximum.",
    )
    user_ids = fields.Many2many(
        'res.users', 'sale_credit_level_user_rel', 'level_id', 'user_id',
        string="Approvers", domain=[('share', '=', False)])

    @api.constrains('user_ids')
    def _check_users_are_approvers(self):
        for level in self:
            missing = level.user_ids.filtered(
                lambda u: not u.has_group(APPROVER_GROUP))
            if missing:
                raise ValidationError(_(
                    "These users must first be added to the group "
                    "\"Credit Limit Approver (Sales)\": %s",
                    ', '.join(missing.mapped('name'))))

    @api.model
    def _get_eligible_levels(self, company, excess):
        """Levels allowed to decide a request for ``excess`` (company
        currency): the required level first, then all higher levels."""
        levels = self.sudo().search([('company_id', '=', company.id)])
        if not levels:
            return levels
        required = next(
            (lvl for lvl in levels
             if not lvl.max_excess or excess <= lvl.max_excess),
            levels[-1])  # nobody is high enough: use the top level
        return levels[levels.ids.index(required.id):]
