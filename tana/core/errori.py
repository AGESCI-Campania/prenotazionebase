"""Pagine d'errore statiche: funzionano anche con il database fermo.

Le viste predefinite di Django per 403, 404 e CSRF passano la richiesta al template, quindi
eseguono i context processor (menu del sito, utente), che interrogano il database. Qui i template
si leggono senza richiesta. La 500 predefinita fa già così.
"""

from django.http import HttpRequest, HttpResponse, HttpResponseForbidden, HttpResponseNotFound
from django.template.loader import render_to_string


def accesso_negato(request: HttpRequest, exception: Exception) -> HttpResponse:
    return HttpResponseForbidden(render_to_string("403.html"))


def pagina_non_trovata(request: HttpRequest, exception: Exception) -> HttpResponse:
    return HttpResponseNotFound(render_to_string("404.html"))


def csrf_non_valido(request: HttpRequest, reason: str = "") -> HttpResponse:
    """Impostata in CSRF_FAILURE_VIEW; il motivo lo registra già Django nel log."""
    return HttpResponseForbidden(render_to_string("403_csrf.html"))
