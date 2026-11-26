from odoo import _, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_amount, float_compare

from .utils import ltr

OVERRIDE_GROUP = 'sale_credit_limit_strict.group_credit_limit_override'


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    # ------------------------------------------------------------------
    # Delivery credit-limit check
    # ------------------------------------------------------------------
    def _get_delivery_credit_data(self):
        """Compute the *effective* sale-order amount based on the quantities
        that are actually being delivered (done quantity on each move).

        When a warehouse user increases the done quantity above the originally
        ordered quantity the extra units are not yet reflected in the sale
        order's ``amount_total``.  This helper re-calculates the total so the
        credit check always uses the real amount that will be invoiced.

        Returns (receivable, effective_order_amount, limit) in company currency,
        or None when the check is not applicable for this picking.
        """
        self.ensure_one()

        # Only check outgoing deliveries linked to a confirmed sale order
        sale = self.sale_id
        if not sale or self.picking_type_id.code != 'outgoing':
            return None

        company = sale.company_id
        if not company.account_use_credit_limit:
            return None

        partner = sale.partner_id.commercial_partner_id.with_company(company).sudo()

        # Build a map: sale_line -> done quantity (in line UoM)
        # from the moves of this picking only.
        line_done_qty = {}
        for move in self.move_ids.filtered(lambda m: m.state != 'cancel'):
            sol = move.sale_line_id
            if not sol:
                continue
            # quantity is stored in move's product_uom; convert to SO line UoM
            done_in_line_uom = move.product_uom._compute_quantity(
                move.quantity, sol.product_uom
            )
            line_done_qty[sol] = line_done_qty.get(sol, 0.0) + done_in_line_uom

        # Calculate effective order total:
        # For lines with an increase in done qty, use done qty; otherwise keep original.
        effective_untaxed = 0.0
        for line in sale.order_line.filtered(lambda l: not l.display_type):
            done_qty = line_done_qty.get(line, 0.0)
            # Use the larger of originally ordered qty or done qty
            effective_qty = max(line.product_uom_qty, done_qty)
            # Recompute price_subtotal proportionally if qty changed
            if float_compare(effective_qty, line.product_uom_qty,
                             precision_digits=6) != 0 and line.product_uom_qty:
                ratio = effective_qty / line.product_uom_qty
                effective_untaxed += line.price_subtotal * ratio
            else:
                effective_untaxed += line.price_subtotal

        # Convert to company currency (same logic as sale_order helper)
        order_currency = sale.currency_id
        effective_amount = order_currency._convert(
            effective_untaxed,
            company.currency_id,
            company,
            self.scheduled_date or fields.Date.context_today(self),
        )

        # Partner credit limit
        if partner.use_partner_credit_limit:
            limit = partner.credit_limit
        else:
            limit = partner._fields['credit_limit'].get_company_dependent_fallback(partner)

        return partner.credit, effective_amount, limit

    def button_validate(self):
        """Block validation when delivering would push the partner over their
        credit limit.  Users in the override group are exempt.
        """
        if not self.env.context.get('skip_strict_credit_check') \
                and not self.env.user.has_group(OVERRIDE_GROUP):
            for picking in self.filtered(lambda p: p.state != 'done'):
                result = picking._get_delivery_credit_data()
                if result is None:
                    continue
                receivable, effective_amount, limit = result
                if not limit:
                    continue  # no limit configured
                if (receivable + effective_amount) > limit:
                    # An approved credit override also covers the delivery,
                    # as long as the delivered value stays within the amount
                    # that was approved.
                    cur_rounding = picking.sale_id.company_id.currency_id.rounding
                    approval = picking.sale_id._get_credit_approval('approved')
                    if approval and float_compare(
                            effective_amount, approval.order_amount,
                            precision_rounding=cur_rounding) <= 0:
                        continue
                    cur = picking.sale_id.company_id.currency_id
                    raise UserError(_(
                        "Cannot validate delivery %(picking)s: the credit limit "
                        "of %(limit)s for %(partner)s would be exceeded.\n"
                        "Current receivable: %(rec)s\n"
                        "Effective delivery amount: %(amt)s\n"
                        "Total (receivable + delivery): %(total)s"
                        "\nPlease contact the finance department for further action.",
                        picking=picking.name,
                        limit=format_amount(self.env, limit, cur),
                        partner=picking.sale_id.partner_id.commercial_partner_id.name,
                        rec=format_amount(self.env, receivable, cur),
                        amt=format_amount(self.env, effective_amount, cur),
                        total=format_amount(self.env, receivable + effective_amount, cur),
                    ) + (
                        "\n\n"
                        "لا يمكن التحقق من صحة تسليم الشحنة %(picking)s: حد الائتمان "
                        "البالغ %(limit)s للشريك %(partner)s سيتم تجاوزه.\n"
                        "المستحقات الحالية: %(rec)s\n"
                        "مبلغ التسليم الفعلي: %(amt)s\n"
                        "الإجمالي (المستحقات + التسليم): %(total)s"
                        "\nيرجى التواصل مع قسم المالية لاتخاذ الإجراء اللازم."
                    ) % {
                        'picking': picking.name,
                        'limit': ltr(format_amount(self.env, limit, cur)),
                        'partner': picking.sale_id.partner_id._get_arabic_display_name(),
                        'rec': ltr(format_amount(self.env, receivable, cur)),
                        'amt': ltr(format_amount(self.env, effective_amount, cur)),
                        'total': ltr(format_amount(self.env, receivable + effective_amount, cur)),
                    })
        return super().button_validate()

