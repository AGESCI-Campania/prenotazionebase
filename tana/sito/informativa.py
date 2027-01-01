"""Informativa sul trattamento dei dati (D-18, D-34): una pagina del sito curata dalla redazione.

Nasce in bozza con `manage.py dati_iniziali`; i collegamenti compaiono solo quando è pubblicata.
"""

from django.utils.html import format_html
from django.utils.safestring import SafeString

from .models import HomePage

SLUG = "informativa-privacy"


def url() -> str:
    """Indirizzo della pagina pubblicata, vuoto se è ancora in bozza."""
    home = HomePage.objects.first()
    if home is None:
        return ""
    pagina = home.get_children().live().filter(slug=SLUG).first()
    return (pagina.url or "") if pagina else ""


def testo_con_link(frase: str, testo_link: str, *, senza_pagina: str = "") -> SafeString | str:
    """`frase` con `{link}` verso l'informativa (in una scheda nuova, per non perdere i dati del
    modulo); se non è pubblicata, `senza_pagina`."""
    indirizzo = url()
    if not indirizzo:
        return senza_pagina
    link = format_html('<a href="{}" target="_blank" rel="noopener">{}</a>', indirizzo, testo_link)
    return format_html(frase, link=link)
