from odoo import models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def _get_arabic_display_name(self):
        """Name to use inside the Arabic part of validation messages.

        Uses the commercial partner's ``arabic_name`` and falls back to the
        regular name when it is empty (or when the field does not exist).
        """
        self.ensure_one()
        commercial = self.commercial_partner_id
        arabic = ''
        if 'arabic_name' in commercial._fields:
            arabic = commercial.arabic_name
        return arabic or commercial.name
