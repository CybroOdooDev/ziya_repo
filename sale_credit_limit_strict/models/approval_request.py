from markupsafe import Markup

from odoo import _, models

from .sale_order import CATEGORY_XMLID


class ApprovalRequest(models.Model):
    """Mirror the life of a credit-limit override request in the chatter of
    the sales order it refers to (Reference = order number)."""
    _inherit = 'approval.request'

    def _log_credit_history(self, event):
        category = self.env.ref(CATEGORY_XMLID, raise_if_not_found=False)
        if not category:
            return
        for request in self.filtered(
                lambda r: r.category_id == category and r.reference):
            order = self.env['sale.order'].sudo().search(
                [('name', '=', request.reference)], limit=1)
            if not order:
                continue
            if event == 'approved':
                text = (
                    _("approved by %s. The order can now be confirmed.",
                      self.env.user.name)
                    if request.request_status == 'approved' else
                    _("approved by %s, waiting for the other approvers.",
                      self.env.user.name))
            else:
                text = {
                    'submitted': _("submitted for approval by %s.",
                                   self.env.user.name),
                    'refused': _("refused by %s.", self.env.user.name),
                    'cancelled': _("cancelled by %s.", self.env.user.name),
                    'withdrawn': _("withdrawn by %s.", self.env.user.name),
                }[event]
            link = Markup(
                '<a href="#" data-oe-model="approval.request" '
                'data-oe-id="%s">%s</a>') % (request.id, request.name)
            order.message_post(
                body=Markup(_("Credit limit approval request %(req)s %(text)s"))
                % {'req': link, 'text': text},
                subtype_xmlid='mail.mt_note')

    def action_confirm(self, *args, **kwargs):
        res = super().action_confirm(*args, **kwargs)
        self._log_credit_history('submitted')
        return res

    def action_approve(self, *args, **kwargs):
        res = super().action_approve(*args, **kwargs)
        self._log_credit_history('approved')
        return res

    def action_refuse(self, *args, **kwargs):
        res = super().action_refuse(*args, **kwargs)
        self._log_credit_history('refused')
        return res

    def action_cancel(self, *args, **kwargs):
        res = super().action_cancel(*args, **kwargs)
        self._log_credit_history('cancelled')
        return res

    def action_withdraw(self, *args, **kwargs):
        res = super().action_withdraw(*args, **kwargs)
        self._log_credit_history('withdrawn')
        return res
