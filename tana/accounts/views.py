"""Endpoint per le altre piattaforme regionali. Le pagine di accesso sono di allauth."""

import json

from django.core.exceptions import RequestDataTooBig
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from . import ruoli_timone


def _errore(stato: int, testo: str) -> JsonResponse:
    risposta = JsonResponse({"errore": testo}, status=stato)
    risposta["Cache-Control"] = "no-store"
    return risposta


@csrf_exempt  # niente cookie né sessione: vale solo il token
def ruoli_per_timone(request: HttpRequest) -> JsonResponse:
    """`POST /api/integrazioni/v1/ruoli` (D-35). Il limite di richieste (429) è nell'nginx
    interno, la manutenzione (503) nel suo middleware."""
    if not ruoli_timone.attivo():
        return _errore(404, "Servizio non attivo.")
    if not ruoli_timone.autorizzato(request.headers.get("Authorization", "")):
        risposta = _errore(401, "Token assente o errato.")
        risposta["WWW-Authenticate"] = "Bearer"
        return risposta
    if request.method != "POST":
        risposta = _errore(405, "Solo POST.")
        risposta["Allow"] = "POST"
        return risposta
    try:
        persone = ruoli_timone.leggi(json.loads(request.body))
    except ruoli_timone.RichiestaErrata as errore:
        return _errore(422, str(errore))
    except ValueError, RecursionError, RequestDataTooBig:
        return _errore(422, "Il corpo non è un JSON valido.")
    risposta = JsonResponse(ruoli_timone.comunica(persone))
    risposta["Cache-Control"] = "no-store"
    return risposta
