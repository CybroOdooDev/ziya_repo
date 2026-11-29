def ltr(text):
    """Isolate ``text`` as left-to-right inside an RTL (Arabic) paragraph so
    amounts such as '﷼ 1,000.00' keep the same visual order as in English."""
    return '\u2066%s\u2069' % text
