"""Editor del sito: ritorno all'area di gestione dal menu di Wagtail; pagine e documenti riservati
a un gruppo, che seguono la durata dei ruoli di Sestante (D-38)."""

from typing import Any

from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.urls import reverse
from wagtail import hooks
from wagtail.admin.menu import MenuItem
from wagtail.models import BaseViewRestriction

from tana.accounts import permessi, sessione
from tana.accounts.services import gruppi_spenti, ruoli_attivi


class VoceGestione(MenuItem):
    def is_shown(self, request: Any) -> bool:
        return permessi.vede_tutte_le_prenotazioni(request.user)


@hooks.register("register_admin_menu_item")
def voce_gestione() -> MenuItem:
    return VoceGestione(
        "Gestione prenotazioni", reverse("gestione:cruscotto"), icon_name="arrow-left", order=1
    )


def _gruppi_ancora_validi(request: HttpRequest, restrizioni: Any) -> HttpResponse | None:
    """Wagtail guarda solo i gruppi dell'utente: qui contano quelli dei ruoli attivi adesso."""
    utente: Any = request.user
    if not utente.is_authenticated or utente.is_superuser:
        return None  # chi non è entrato lo ferma Wagtail
    validi = None
    for restrizione in restrizioni:
        if restrizione.restriction_type != BaseViewRestriction.GROUPS:
            continue
        if validi is None:
            validi = utente.groups.exclude(name__in=gruppi_spenti(ruoli_attivi(utente)))
        if not restrizione.groups.filter(pk__in=validi.values("pk")).exists():
            if sessione.da_rinnovare(request):
                return sessione.passa_da_sestante(request)
            raise PermissionDenied
    return None


@hooks.register("before_serve_page")
def pagina_per_gruppi(
    page: Any, request: HttpRequest, serve_args: Any, serve_kwargs: Any
) -> HttpResponse | None:
    return _gruppi_ancora_validi(request, page.get_view_restrictions())


@hooks.register("before_serve_document")
def documento_per_gruppi(document: Any, request: HttpRequest) -> HttpResponse | None:
    return _gruppi_ancora_validi(request, document.collection.get_view_restrictions())
