"""Durata dei ruoli globali nella sessione (D-38, regola comune delle piattaforme).

I ruoli che arrivano da Sestante valgono solo in una sessione aperta con Sestante e per 4 ore
dall'ultima lettura dei gruppi; poi si ripassa da Sestante. Ruoli locali e superutente di
emergenza non cambiano.
"""

import datetime
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode, urlsplit

from allauth.account.internal.flows.login import get_authentication_records
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

DURATA = datetime.timedelta(hours=4)
# Aprendo una pagina si ripassa un'ora prima: resta sempre il tempo di inviare un modulo
RINNOVO = datetime.timedelta(hours=3)
# Gestione ed editor del sito: qui i ruoli servono sempre
PERCORSI = ("/gestione/", "/cms/")
PERCORSI_ESCLUSI = ("/cms/login/", "/cms/logout/")


def eta_lettura(request: Any) -> datetime.timedelta | None:
    """Da quanto tempo questa sessione ha letto i gruppi da Sestante; None se non l'ha mai fatto."""
    letture = [
        float(r.get("at") or 0)
        for r in get_authentication_records(request, request.user)
        if isinstance(r, dict)
        and (r.get("method"), r.get("provider")) == ("socialaccount", "sestante")
    ]
    return datetime.timedelta(seconds=time.time() - max(letture)) if letture else None


def _apre_una_pagina(request: HttpRequest) -> bool:
    """Navigazione del browser, non la richiesta di uno script o di un riquadro come l'anteprima
    dell'editor, che non possono passare da Sestante."""
    # «empty» è anche una pagina chiesta dal service worker (D-22): lì decide Sec-Fetch-Mode
    if request.headers.get("Sec-Fetch-Dest", "document") not in ("document", "empty"):
        return False
    modo = request.headers.get("Sec-Fetch-Mode")
    if modo:
        return modo == "navigate"
    return request.headers.get("X-Requested-With") != "XMLHttpRequest" and "text/html" in (
        request.headers.get("Accept", "text/html")
    )


def _pagina_di_partenza(request: HttpRequest) -> str:
    """La pagina del modulo inviato, se è di Tana."""
    provenienza = request.headers.get("Referer", "")
    if url_has_allowed_host_and_scheme(provenienza, {request.get_host()}):
        parti = urlsplit(provenienza)
        if parti.path.startswith("/") and not parti.path.startswith("//"):
            return parti.path + (f"?{parti.query}" if parti.query else "")
    return reverse("gestione:cruscotto")


def passa_da_sestante(request: HttpRequest) -> HttpResponse:
    """Nuovo accesso con Sestante, che rilegge i gruppi, e ritorno alla stessa pagina."""
    if request.method in ("GET", "HEAD"):
        ritorno = request.get_full_path()
        messages.info(
            request, "Per continuare conferma l'accesso con Sestante: serve ogni poche ore."
        )
    else:
        ritorno = _pagina_di_partenza(request)
        messages.error(
            request,
            "L'accesso con Sestante è scaduto e i dati inviati non sono stati salvati: "
            "conferma l'accesso e riprova.",
        )
    accesso = reverse("openid_connect_login", kwargs={"provider_id": "sestante"})
    return HttpResponseRedirect(f"{accesso}?{urlencode({'next': ritorno})}")


class RuoliSestanteMiddleware:
    """Spegne i ruoli globali letti da troppo tempo e, dove servono, rimanda a Sestante.

    Dopo il nuovo accesso la lettura è recente, oppure il ruolo non c'è più: niente cicli.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        utente: Any = request.user
        if (
            utente.is_authenticated
            and not utente.is_superuser
            # Anche i ruoli sospesi: il nuovo accesso li riattiva
            and utente.nomine.filter(da_sso=True, attiva=True).exists()
        ):
            eta = eta_lettura(request)
            scaduta = eta is None or eta >= DURATA
            utente.ruoli_sestante_in_sessione = not scaduta
            if request.path.startswith(PERCORSI) and not request.path.startswith(PERCORSI_ESCLUSI):
                pagina = _apre_una_pagina(request)
                lettura = request.method in ("GET", "HEAD")
                if pagina and (scaduta or (lettura and eta is not None and eta >= RINNOVO)):
                    return passa_da_sestante(request)
                if scaduta:
                    raise PermissionDenied
        return self.get_response(request)

    def process_exception(self, request: HttpRequest, errore: Exception) -> HttpResponse | None:
        """Ricevute e documenti delle prenotazioni, che chi gestisce apre fuori da /gestione/: il
        permesso può mancare solo perché la lettura è vecchia."""
        if (
            isinstance(errore, (PermissionDenied, Http404))
            and request.path.startswith("/prenotazioni/")
            and da_rinnovare(request)
        ):
            return passa_da_sestante(request)
        return None


def da_rinnovare(request: HttpRequest) -> bool:
    """I ruoli globali sono spenti e la persona può ripassare subito da Sestante."""
    return (
        not getattr(request.user, "ruoli_sestante_in_sessione", True)
        and request.method in ("GET", "HEAD")
        and _apre_una_pagina(request)
    )
