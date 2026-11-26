def ltr(text):
    """Isolate ``text`` as left-to-right inside an RTL (Arabic) paragraph so
    amounts such as '﷼ 1,000.00' keep the same visual order as in English."""
    return '\u2066%s\u2069' % text


def reload_notification(title, message, notif_type='success'):
    """Client action: show a toast, then soft-reload the current view so the
    form behind a dialog/wizard reflects the new approval state."""
    return {
        'type': 'ir.actions.client',
        'tag': 'display_notification',
        'params': {
            'title': title,
            'message': message,
            'type': notif_type,
            'sticky': False,
            'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
        },
    }
