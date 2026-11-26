{
    'name': 'Sale Credit Limit Strict',
    'version': '18.0.1.4.1',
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
Approval workflow:
 * When confirmation is blocked, the validation message has a "Submit for
   Approval" button (a "Request Credit Approval" button also exists on the
   order form).
 * Approvers are configured as a hierarchy (Sales > Configuration > Credit
   Approval Levels). Each level can approve an excess up to a maximum amount;
   higher levels can approve everything below them.
 * Eligible approvers get an inbox notification and a To-Do activity, and
   approve/reject from Sales > Orders > Credit Approvals.
 * An approved request lets the order be confirmed and delivered above the
   limit. Increasing the order total afterwards invalidates the approval.
Requires "Customer Credit Limit" to be enabled in Invoicing settings.
""",
    'depends': ['sale', 'account', 'sale_stock', 'mail'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'views/credit_approval_wizard_views.xml',
        'views/credit_approval_views.xml',
        'views/sale_order_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'sale_credit_limit_strict/static/src/css/credit_limit_rtl.css',
        ],
    },
    'installable': True,
    'license': 'LGPL-3',
}
