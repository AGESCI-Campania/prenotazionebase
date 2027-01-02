from django.conf import settings
from django.http import HttpRequest

from tana.aggiornamenti.services import versione_installata


def manuale(request: HttpRequest) -> dict[str, str]:
    """Link al manuale d'uso nel footer e nel menu della gestione."""
    return {"manuale_url": settings.MANUALE_URL}


def versione(request: HttpRequest) -> dict[str, str]:
    """Versione di Tana con cui è stata creata la pagina («App» nel piè di pagina)."""
    return {"versione_tana": versione_installata()}
