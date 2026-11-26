from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import RedirectWarning, UserError
from odoo.tools import float_compare, format_amount

from .utils import ltr

OVERRIDE_GROUP = 'sale_credit_limit_strict.group_credit_limit_override'


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @api.model
    def _strict_check_bypassed(self):
        """Users in the override group (or code passing the context key)
        skip all checks of this module."""
        return bool(
            self.env.context.get('skip_strict_credit_check')
            or self.env.user.has_group(OVERRIDE_GROUP)
        )

    # ------------------------------------------------------------------
    # Credit-limit approval workflow (fields)
    # ------------------------------------------------------------------
    credit_approval_ids = fields.One2many(
        'sale.credit.approval', 'order_id', string="Credit Approvals")
    credit_approval_count = fields.Integer(
        compute='_compute_credit_approval_count')
    credit_approval_state = fields.Selection([
        ('none', "None"),
        ('pending', "Pending"),
        ('approved', "Approved"),
        ('rejected', "Rejected"),
    ], compute='_compute_credit_approval_state')

    def _compute_credit_approval_count(self):
        for order in self:
            order.credit_approval_count = len(order.sudo().credit_approval_ids)

    @api.depends('credit_approval_ids.state', 'amount_total', 'currency_id',
                 'date_order', 'partner_id')
    def _compute_credit_approval_state(self):
        for order in self:
            requests = order.sudo().credit_approval_ids
            if not requests:
                order.credit_approval_state = 'none'
            elif order._get_credit_approval('approved'):
                order.credit_approval_state = 'approved'
            elif order._get_credit_approval('pending'):
                order.credit_approval_state = 'pending'
            elif requests[0].state == 'rejected':  # latest first
                order.credit_approval_state = 'rejected'
            else:
                order.credit_approval_state = 'none'

    # ------------------------------------------------------------------
    # Credit-limit approval workflow (logic)
    # ------------------------------------------------------------------
    def _get_credit_approval(self, state):
        """Latest request in ``state`` that still covers this order.

        A request only covers the order for the same customer and as long as
        the order total has not grown since the request, so editing an
        approved order invalidates the approval.
        """
        self.ensure_one()
        amount = self._get_order_amount_company_currency()
        rounding = self.company_id.currency_id.rounding
        commercial = self.partner_id.commercial_partner_id
        for request in self.sudo().credit_approval_ids:
            if (request.state == state
                    and request.partner_id == commercial
                    and float_compare(amount, request.order_amount,
                                      precision_rounding=rounding) <= 0):
                return request
        return self.env['sale.credit.approval']

    def _create_credit_approval_request(self, reason):
        """Create the request, route it to the right approvers and notify
        them. Returns the new request."""
        self.ensure_one()
        if self.state not in ('draft', 'sent'):
            raise UserError(_("Only quotations can be sent for approval."))
        exceeded, receivable, order_amount, limit = self._strict_credit_exceeded()
        if not exceeded:
            raise UserError(_(
                "The credit limit is not exceeded by this order, so no "
                "approval is needed."))
        if self._get_credit_approval('pending'):
            raise UserError(_(
                "An approval request is already pending for this order."))
        # a pending request for an older (smaller) amount is obsolete
        self.sudo().credit_approval_ids._cancel()

        excess = receivable + order_amount - limit
        levels = self.env['sale.credit.approval.level']._get_eligible_levels(
            self.company_id, excess)
        approvers = levels.user_ids - self.env.user
        if not approvers:
            raise UserError(_(
                "No credit-limit approver is configured for this amount "
                "(other than yourself). Ask your administrator to set up "
                "Sales > Configuration > Credit Approval Levels."))

        request = self.env['sale.credit.approval'].sudo().create({
            'order_id': self.id,
            'partner_id': self.partner_id.commercial_partner_id.id,
            'requested_by': self.env.user.id,
            'reason': reason,
            'credit_limit': limit,
            'receivable': receivable,
            'order_amount': order_amount,
            'excess': excess,
            'level_id': levels[0].id,
            'approver_ids': [(6, 0, approvers.ids)],
        })
        request._notify_approvers()
        self.message_post(body=Markup(
            _("Credit limit approval requested (%(req)s) from: %(users)s")
        ) % {'req': request.name, 'users': ', '.join(approvers.mapped('name'))})
        return request

    def action_request_credit_approval(self):
        """Header button: open the 'submit for approval' dialog."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'sale_credit_limit_strict.action_credit_approval_request_wizard')
        action['context'] = {'default_order_id': self.id}
        return action

    def action_view_credit_approvals(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'sale_credit_limit_strict.action_credit_approval')
        action['domain'] = [('order_id', '=', self.id)]
        action['context'] = {'create': False}
        return action

    def _action_cancel(self):
        self.sudo().credit_approval_ids._cancel()
        return super()._action_cancel()

    # ------------------------------------------------------------------
    # Feature 1: credit limit = receivable + current quotation
    # ------------------------------------------------------------------
    def _get_order_amount_company_currency(self):
        self.ensure_one()
        company = self.company_id
        return self.currency_id._convert(
            self.amount_total,
            company.currency_id,
            company,
            self.date_order or fields.Date.context_today(self),
        )

    def _get_strict_credit_data(self):
        """Return (receivable, order_amount, limit) in company currency.

        Receivable = posted receivable balance of the commercial partner.
        Confirmed-but-not-invoiced sales orders are intentionally ignored.
        """
        self.ensure_one()
        company = self.company_id
        # sudo: salespeople may not have accounting access rights
        partner = self.partner_id.commercial_partner_id.with_company(company).sudo()
        order_amount = self._get_order_amount_company_currency()
        if partner.use_partner_credit_limit:
            limit = partner.credit_limit
        else:
            limit = partner._fields['credit_limit'].get_company_dependent_fallback(partner)
        return partner.credit, order_amount, limit

    def _strict_credit_exceeded(self):
        """Return (exceeded, receivable, order_amount, limit)."""
        self.ensure_one()
        receivable, order_amount, limit = self._get_strict_credit_data()
        exceeded = bool(limit) and (receivable + order_amount) > limit
        return exceeded, receivable, order_amount, limit

    @api.depends('company_id', 'partner_id', 'amount_total', 'currency_id', 'date_order')
    def _compute_partner_credit_warning(self):
        for order in self:
            order.partner_credit_warning = ''
            company = order.company_id
            if not (company.account_use_credit_limit
                    and order.state in ('draft', 'sent')
                    and order.partner_id):
                continue
            exceeded, receivable, order_amount, limit = order._strict_credit_exceeded()
            if exceeded:
                cur = company.currency_id
                order.partner_credit_warning = _(
                    "%(partner)s has reached its credit limit of: %(limit)s\n"
                    "Total receivable: %(rec)s\n"
                    "This quotation: %(amt)s\n"
                    "Total amount due (including this document): %(total)s",
                    partner=order.partner_id.commercial_partner_id.name,
                    limit=format_amount(self.env, limit, cur),
                    rec=format_amount(self.env, receivable, cur),
                    amt=format_amount(self.env, order_amount, cur),
                    total=format_amount(self.env, receivable + order_amount, cur),
                ) + (
                    "\n\n"
                    "%(partner)s وصل إلى حد الائتمان الخاص به: %(limit)s\n"
                    "إجمالي المستحقات: %(rec)s\n"
                    "هذا عرض الأسعار: %(amt)s\n"
                    "إجمالي المبلغ المستحق (بما في ذلك هذا المستند): %(total)s"
                ) % {
                    'partner': order.partner_id._get_arabic_display_name(),
                    'limit': ltr(format_amount(self.env, limit, cur)),
                    'rec': ltr(format_amount(self.env, receivable, cur)),
                    'amt': ltr(format_amount(self.env, order_amount, cur)),
                    'total': ltr(format_amount(self.env, receivable + order_amount, cur)),
                }

    # ------------------------------------------------------------------
    # Feature 2: no new order while another confirmed order is not invoiced
    # ------------------------------------------------------------------
    @api.model
    def _get_pending_uninvoiced_orders(self, partner, company, exclude_ids=()):
        """Confirmed sales orders of the customer (commercial partner) that
        have no posted customer invoice yet.

        Uses sudo so a salesperson restricted to "own documents" still sees
        the orders created by colleagues.
        """
        if not partner:
            return self.browse()
        commercial = partner.commercial_partner_id
        orders = self.sudo().search([
            ('partner_id.commercial_partner_id', '=', commercial.id),
            ('company_id', '=', company.id),
            ('state', '=', 'sale'),
            ('amount_total', '>', 0),
            ('id', 'not in', list(exclude_ids)),
        ])
        return orders.filtered(
            lambda o: not o.invoice_ids.filtered(
                lambda m: m.move_type == 'out_invoice' and m.state == 'posted'
            )
        )

    @api.model
    def _pending_invoice_message(self, partner, pending):
        names = ', '.join(pending[:10].mapped('name'))
        if len(pending) > 10:
            names += _(" and %s more", len(pending) - 10)
        return _(
            "%(partner)s already has confirmed sales order(s) that are not "
            "invoiced yet: %(orders)s.\n"
            "Please create and post the invoice for these order(s) before "
            "creating another sales order."
            "\nPlease contact the finance department for further action.",
            partner=partner.commercial_partner_id.name,
            orders=names,
        ) + (
            "\n\n"
            "%(partner)s لديه بالفعل أمر (أوامر) مبيعات مؤكدة لم يتم إصدار فاتورة لها بعد: %(orders)s.\n"
            "يرجى إنشاء الفاتورة وترحيلها لهذه الأوامر قبل إنشاء أمر مبيعات آخر."
            "\nيرجى التواصل مع قسم المالية لاتخاذ الإجراء اللازم."
        ) % {
            'partner': partner._get_arabic_display_name(),
            'orders': names,
        }

    @api.onchange('partner_id')
    def _onchange_partner_pending_invoice_warning(self):
        """Early warning as soon as the customer is selected."""
        if not self.partner_id or self._strict_check_bypassed():
            return
        company = self.company_id or self.env.company
        exclude = [self._origin.id] if self._origin.id else []
        pending = self._get_pending_uninvoiced_orders(
            self.partner_id, company, exclude)
        if pending:
            return {'warning': {
                'title': _("Pending invoice"),
                'message': self._pending_invoice_message(self.partner_id, pending),
            }}

    @api.model_create_multi
    def create(self, vals_list):
        if not self._strict_check_bypassed():
            for vals in vals_list:
                partner_id = vals.get('partner_id')
                if not partner_id:
                    continue
                company = self.env['res.company'].browse(
                    vals.get('company_id') or self.env.company.id)
                partner = self.env['res.partner'].browse(partner_id)
                pending = self._get_pending_uninvoiced_orders(partner, company)
                if pending:
                    raise UserError(self._pending_invoice_message(partner, pending))
        return super().create(vals_list)

    # ------------------------------------------------------------------
    # Confirmation: both checks
    # ------------------------------------------------------------------
    def action_confirm(self):
        approvals_used = {}
        if not self._strict_check_bypassed():
            for order in self:
                if order.state not in ('draft', 'sent'):
                    continue

                # Feature 2: another confirmed order still waiting for invoice
                pending = self._get_pending_uninvoiced_orders(
                    order.partner_id, order.company_id, exclude_ids=order.ids)
                if pending:
                    raise UserError(
                        self._pending_invoice_message(order.partner_id, pending))

                # Feature 1: credit limit (overridable through approval)
                if not order.company_id.account_use_credit_limit:
                    continue
                exceeded, receivable, order_amount, limit = \
                    order._strict_credit_exceeded()
                if not exceeded:
                    continue

                approval = order._get_credit_approval('approved')
                if approval:
                    approvals_used[order.id] = approval
                    continue

                cur = order.company_id.currency_id
                fmt = {
                    'order': order.name,
                    'limit': format_amount(self.env, limit, cur),
                    'partner': order.partner_id.commercial_partner_id.name,
                    'rec': format_amount(self.env, receivable, cur),
                    'amt': format_amount(self.env, order_amount, cur),
                    'total': format_amount(self.env, receivable + order_amount, cur),
                }
                fmt_ar = {
                    'order': order.name,
                    'limit': ltr(fmt['limit']),
                    'partner': order.partner_id._get_arabic_display_name(),
                    'rec': ltr(fmt['rec']),
                    'amt': ltr(fmt['amt']),
                    'total': ltr(fmt['total']),
                }

                waiting = order._get_credit_approval('pending')
                if waiting:
                    raise UserError(_(
                        "Cannot confirm %(order)s: the credit-limit approval "
                        "request %(req)s is still pending. The approvers have "
                        "been notified.", order=order.name, req=waiting.name,
                    ) + (
                        "\n\n"
                        "لا يمكن تأكيد %(order)s: طلب الموافقة على تجاوز حد "
                        "الائتمان %(req)s ما زال قيد الانتظار. "
                        "تم إشعار المعتمدين."
                    ) % {'order': order.name, 'req': waiting.name})

                message = _(
                    "Cannot confirm %(order)s: the credit limit of %(limit)s "
                    "for %(partner)s would be exceeded.\n"
                    "Receivable: %(rec)s + this order: %(amt)s = %(total)s\n"
                    "You can submit this order for approval to override the "
                    "credit limit.",
                    **fmt,
                ) + (
                    "\n\n"
                    "لا يمكن تأكيد %(order)s: سيتم تجاوز حد الائتمان البالغ "
                    "%(limit)s للشريك %(partner)s.\n"
                    "المستحقات: %(rec)s + هذا الأمر: %(amt)s = %(total)s\n"
                    "يمكنك إرسال هذا الأمر للحصول على موافقة لتجاوز "
                    "حد الائتمان."
                ) % fmt_ar

                last = order.sudo().credit_approval_ids[:1]
                if last and last.state == 'rejected':
                    message += "\n\n" + _(
                        "The last approval request was rejected by %(user)s: "
                        "%(note)s", user=last.decided_by.name,
                        note=last.decision_note or '-')
                # RedirectWarning shows the message with an extra button that
                # opens the "submit for approval" dialog.
                action = self.env.ref(
                    'sale_credit_limit_strict.action_credit_approval_request_wizard')
                raise RedirectWarning(
                    message,
                    action.id,
                    _("Submit for Approval") + " / إرسال للموافقة",
                    additional_context={'default_order_id': order.id},
                )

        res = super().action_confirm()
        for order in self:
            approval = approvals_used.get(order.id)
            if approval:
                order.message_post(body=_(
                    "Confirmed above the credit limit using approval %(req)s "
                    "(approved by %(user)s).",
                    req=approval.name, user=approval.decided_by.name))
        return res
