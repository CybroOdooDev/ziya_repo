from odoo import _, api, fields, models
from odoo.exceptions import RedirectWarning, UserError
from odoo.tools import float_compare, format_amount

from .utils import ltr

OVERRIDE_GROUP = 'sale_credit_limit_strict.group_credit_limit_override'
CATEGORY_XMLID = 'sale_credit_limit_strict.approval_category_credit_override'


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
    # Credit-limit override through the Approvals app
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Approval status shown on the order (banner + smart button)
    # ------------------------------------------------------------------
    credit_approval_count = fields.Integer(
        compute='_compute_credit_approval_info')
    credit_approval_status = fields.Selection([
        ('new', "Not submitted"),
        ('pending', "Pending approval"),
        ('approved', "Approved"),
        ('refused', "Refused"),
        ('cancel', "Cancelled"),
        ('outdated', "Approved amount exceeded"),
    ], compute='_compute_credit_approval_info')

    def _compute_credit_approval_info(self):
        status_map = {
            'new': 'new', 'pending': 'pending', 'refused': 'refused',
            'cancel': 'cancel',
        }
        for order in self:
            requests = order._credit_approval_requests() if order.id \
                else self.env['approval.request']
            order.credit_approval_count = len(requests)
            if not requests:
                order.credit_approval_status = False
            elif order._credit_override_approved():
                order.credit_approval_status = 'approved'
            elif requests[0].request_status == 'approved':
                # approved, but the order total has grown since
                order.credit_approval_status = 'outdated'
            else:
                order.credit_approval_status = status_map.get(
                    requests[0].request_status, False)

    def _credit_request_context(self, limit, receivable, order_amount):
        """Defaults that pre-fill the Approvals request."""
        self.ensure_one()
        cur = self.company_id.currency_id
        context = {
            'default_name': _("Credit limit override: %s", self.name),
            'default_reference': self.name,
            'default_amount': self.amount_total,
            'default_partner_id': self.partner_id.commercial_partner_id.id,
            'default_reason': _(
                "Credit limit of %(limit)s for %(partner)s exceeded. "
                "Receivable: %(rec)s + this order: %(amt)s = %(total)s.",
                limit=format_amount(self.env, limit, cur),
                partner=self.partner_id.commercial_partner_id.name,
                rec=format_amount(self.env, receivable, cur),
                amt=format_amount(self.env, order_amount, cur),
                total=format_amount(self.env, receivable + order_amount, cur)),
        }
        category = self._credit_category()
        if category:
            context['default_category_id'] = category.id
        return context

    def action_request_credit_approval(self):
        """Header button: open the pre-filled Approvals request."""
        self.ensure_one()
        exceeded, receivable, order_amount, limit = self._strict_credit_exceeded()
        if not exceeded:
            raise UserError(_(
                "The credit limit is not exceeded by this order, so no "
                "approval is needed."))
        action = self.env['ir.actions.act_window']._for_xml_id(
            'sale_credit_limit_strict.action_credit_override_request')
        action['context'] = self._credit_request_context(
            limit, receivable, order_amount)
        return action

    def action_view_credit_approvals(self):
        self.ensure_one()
        requests = self._credit_approval_requests()
        action = {
            'type': 'ir.actions.act_window',
            'name': _("Credit Limit Approvals"),
            'res_model': 'approval.request',
            'domain': [('id', 'in', requests.ids)],
        }
        if len(requests) == 1:
            action.update(view_mode='form', res_id=requests.id)
        else:
            action.update(view_mode='list,form')
        return action

    @api.model
    def _ensure_credit_override_category(self):
        """Create the "Credit Limit Override" Approval Type once (called from
        the module data on install/upgrade). Approvers are added by the
        administrator in Approvals > Configuration > Approval Types."""
        if self.env.ref(CATEGORY_XMLID, raise_if_not_found=False):
            return
        Category = self.env['approval.category'].sudo()
        vals = {
            'name': "Credit Limit Override",
            'has_reference': 'required',  # = the order number
            'has_amount': 'required',     # = the order total
            'approval_minimum': 1,
        }
        category = Category.create(
            {k: v for k, v in vals.items() if k in Category._fields})
        module, name = CATEGORY_XMLID.split('.')
        self.env['ir.model.data'].sudo().create({
            'module': module, 'name': name,
            'model': 'approval.category', 'res_id': category.id,
            'noupdate': True,
        })

    def _credit_category(self):
        return self.env.ref(CATEGORY_XMLID, raise_if_not_found=False)

    def _credit_approval_requests(self):
        """Approvals requests whose Reference is this order's number, newest
        first."""
        self.ensure_one()
        domain = [('reference', '=', self.name)]
        category = self._credit_category()
        if category:
            domain.append(('category_id', '=', category.id))
        return self.env['approval.request'].sudo().search(domain, order='id desc')

    def _credit_override_approved(self):
        """Return the approved request covering this order, if any.

        An approval only covers the order while the order total does not
        exceed the Amount that was approved (when the request has one).
        """
        self.ensure_one()
        rounding = self.currency_id.rounding
        for request in self._credit_approval_requests():
            if request.request_status != 'approved':
                continue
            if not request.amount or float_compare(
                    self.amount_total, request.amount,
                    precision_rounding=rounding) <= 0:
                return request
        return self.env['approval.request']

    # ------------------------------------------------------------------
    # Feature 1: credit limit = receivable + current quotation
    # ------------------------------------------------------------------
    def _get_strict_credit_data(self):
        """Return (receivable, order_amount, limit) in company currency.

        Receivable = posted receivable balance of the commercial partner.
        Confirmed-but-not-invoiced sales orders are intentionally ignored.
        """
        self.ensure_one()
        company = self.company_id
        # sudo: salespeople may not have accounting access rights
        partner = self.partner_id.commercial_partner_id.with_company(company).sudo()
        order_amount = self.currency_id._convert(
            self.amount_total,
            company.currency_id,
            company,
            self.date_order or fields.Date.context_today(self),
        )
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

                # Feature 1: credit limit (overridable through Approvals)
                if not order.company_id.account_use_credit_limit:
                    continue
                exceeded, receivable, order_amount, limit = \
                    order._strict_credit_exceeded()
                if not exceeded:
                    continue

                approval = order._credit_override_approved()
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

                last = order._credit_approval_requests()[:1]
                if last and last.request_status == 'pending':
                    raise UserError(_(
                        "Cannot confirm %(order)s: the credit-limit approval "
                        "request is still pending.", order=order.name,
                    ) + (
                        "\n\n"
                        "لا يمكن تأكيد %(order)s: طلب الموافقة على تجاوز حد "
                        "الائتمان ما زال قيد الانتظار."
                    ) % {'order': order.name})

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
                if last and last.request_status == 'refused':
                    message += "\n\n" + _(
                        "The last approval request (%s) was refused.",
                        last.name)

                # RedirectWarning = message + a button that opens a new,
                # pre-filled request in the Approvals app.
                context = order._credit_request_context(
                    limit, receivable, order_amount)
                action = self.env.ref(
                    'sale_credit_limit_strict.action_credit_override_request')
                raise RedirectWarning(
                    message,
                    action.id,
                    _("Submit for Approval") + " / إرسال للموافقة",
                    additional_context=context,
                )

        res = super().action_confirm()
        for order in self:
            approval = approvals_used.get(order.id)
            if approval:
                order.message_post(body=_(
                    "Confirmed above the credit limit using approval "
                    "request %s.", approval.name))
        return res
