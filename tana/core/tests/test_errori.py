"""Pagine d'errore statiche (403, 404, 500 e controllo CSRF)."""

import pytest
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.template.loader import render_to_string
from django.test import Client, RequestFactory
from django.urls import get_callable, get_resolver
from pytest_django.asserts import assertTemplateUsed

PAGINE = {
    "403.html": "Non hai i permessi per vedere questa pagina.",
    "404.html": "La pagina che cerchi non esiste o è stata spostata.",
    "500.html": "È un errore nostro, non tuo.",
    "403_csrf.html": "La pagina è rimasta aperta troppo a lungo",
}


def _richiesta():
    richiesta = RequestFactory().get("/")
    richiesta.user = AnonymousUser()
    return richiesta


@pytest.mark.django_db
def test_404_da_indirizzo_inesistente(client):
    risposta = client.get("/questa-pagina-non-esiste/")
    assert risposta.status_code == 404
    assert PAGINE["404.html"] in risposta.content.decode()
    assertTemplateUsed(risposta, "404.html")


@pytest.mark.django_db
def test_csrf_mancante():
    risposta = Client(enforce_csrf_checks=True).post("/accounts/login/", {})
    assert risposta.status_code == 403
    assert PAGINE["403_csrf.html"] in risposta.content.decode()
    assertTemplateUsed(risposta, "403_csrf.html")


@pytest.mark.parametrize(
    ("nome", "stato", "argomenti"),
    [
        ("403.html", 403, {"exception": PermissionDenied()}),
        ("404.html", 404, {"exception": Http404()}),
        ("500.html", 500, {}),
        ("403_csrf.html", 403, {"reason": "prova"}),
    ],
)
def test_viste_configurate_senza_database(nome, stato, argomenti):
    # Viste ricavate dalla configurazione. Senza il marcatore django_db ogni query (per esempio
    # quelle dei context processor) farebbe fallire il test
    if nome == "403_csrf.html":
        vista = get_callable(settings.CSRF_FAILURE_VIEW)
    else:
        vista = get_resolver().resolve_error_handler(stato)
    risposta = vista(_richiesta(), **argomenti)
    assert risposta.status_code == stato
    assert risposta.content.decode() == render_to_string(nome)
    assert PAGINE[nome] in risposta.content.decode()


@pytest.mark.parametrize("nome", PAGINE)
def test_render_senza_database(nome):
    # senza il marcatore django_db ogni query farebbe fallire il test
    assert PAGINE[nome] in render_to_string(nome)


@pytest.mark.parametrize("nome", PAGINE)
def test_pagina_autonoma(nome):
    sorgente = (settings.BASE_DIR / "templates" / nome).read_text(encoding="utf-8")
    for vietato in ("{%", "{{", "{#", "<script", "<link", "src=", "url(", "http:", "https:"):
        assert vietato not in sorgente
    assert '<html lang="it">' in sorgente
    assert '<meta name="robots" content="noindex">' in sorgente
    assert 'name="viewport"' in sorgente
    assert sorgente.count("<h1>") == 1
    assert 'href="/"' in sorgente
