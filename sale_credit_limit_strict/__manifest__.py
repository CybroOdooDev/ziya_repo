{
    'name': 'Sale Credit Limit Strict',
    'version': '18.0.1.6.1',
    'category': 'Sales',
    'summary': 'Credit limit warning and block based on receivable + current order only',
    'description': """
Replaces the standard credit-limit logic on sales orders:
 * Warning: receivable + current quotation amount > credit limit
   (confirmed, not-yet-invoiced sales orders are NOT counted).
 * Confirmation of the order is blocked when the same condition is true,
   unless the user belongs to "Override Credit Limit (Sales)".
Also prevents creating or confirming a sales order for a customer that still
has a confirmed sales order without a posted invoice.
Delivery (stock.picking) check:
 * Validating a delivery is blocked when the effective delivered amount
   (recalculated using the actual done quantities, which may be higher than
   the originally ordered quantities) would push the partner's receivable
   above their credit limit.
Override through the Enterprise Approvals app:
 * The blocking message has a "Submit for Approval" button that opens a
   pre-filled Approvals request (Reference = order number).
 * A "Credit Limit Override" Approval Type is created automatically; add
   its approvers in Approvals > Configuration > Approval Types.
 * The order shows a "Credit Approval" smart button and a status banner, and
   the approval history (submitted/approved/refused...) is logged in its
   chatter.
 * Once the request is approved the order can be confirmed and delivered.
Requires "Customer Credit Limit" to be enabled in Invoicing settings.
""",
    'depends': ['sale', 'account', 'sale_stock', 'approvals'],
    'data': [
        'security/security.xml',
        'data/approval_category.xml',
        'views/approval_actions.xml',
        'views/sale_order_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'sale_credit_limit_strict/static/src/css/credit_limit_rtl.css',
        ],
    },
    'installable': True,
}
