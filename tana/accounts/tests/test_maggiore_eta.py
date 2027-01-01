"""Maggiore età e informativa (D-34)."""

import importlib

import pytest
from django.apps import apps
from django.db import connection
from django.urls import reverse

from tana.accounts.models import MaggioreEta, Ruolo, User
from tana.accounts.services import dichiara_maggiore_eta, e_adulto, nomina, revoca
from tana.prenotazioni import richieste_da_confermare
from tana.prenotazioni.models import RichiestaDaConfermare
from tana.prenotazioni.tests.conftest import dati  # noqa: F401
from tana.prenotazioni.tests.test_area_richiedente import data, passo_1
from tana.prenotazioni.tests.test_richieste_senza_account import compila
from tana.sito import informativa
from tana.sito.models import PaginaContenuto

pytestmark = pytest.mark.django_db

INVIO = reverse("prenotazioni:nuova_passo", kwargs={"passo": 3})


@pytest.fixture
def utente():
    return User.objects.create_user("capo@example.org")


def fino_al_riepilogo(client):
    passo_1(client)
    soggiorno = {"tipo": "ACC", "arrivo": data(30), "partenza": data(33), "persone_acc": 20}
    client.post(reverse("prenotazioni:nuova_passo", kwargs={"passo": 2}), soggiorno)


def test_adulto_da_ruolo_anche_revocato_o_da_dichiarazione(utente):
    assert not e_adulto(utente)
    nomina(utente, Ruolo.PATTUGLIA)
    revoca(utente, Ruolo.PATTUGLIA)
    assert e_adulto(utente)
    altro = User.objects.create_user("altro@example.org")
    dichiara_maggiore_eta(altro)
    assert e_adulto(altro)


def test_la_prima_dichiarazione_resta(utente):
    utente.maggiore_eta = MaggioreEta.CONSIDERATA
    utente.save()
    dichiara_maggiore_eta(utente)
    utente.refresh_from_db()
    prima = utente.maggiore_eta_il
    assert utente.maggiore_eta == MaggioreEta.DICHIARATA and prima
    dichiara_maggiore_eta(utente)
    utente.refresh_from_db()
    assert utente.maggiore_eta_il == prima


def test_migrazione_segna_gli_account_presenti(utente):
    dichiarato = User.objects.create_user("dichiarato@example.org")
    dichiara_maggiore_eta(dichiarato)
    migrazione = importlib.import_module("tana.accounts.migrations.0006_maggiore_eta")
    with connection.schema_editor() as editor:
        migrazione.considera_maggiorenni(apps, editor)
    utente.refresh_from_db()
    dichiarato.refresh_from_db()
    assert utente.maggiore_eta == MaggioreEta.CONSIDERATA and utente.maggiore_eta_il
    assert dichiarato.maggiore_eta == MaggioreEta.DICHIARATA


def test_richiesta_chiede_la_maggiore_eta_una_volta(client, dati, utente):  # noqa: F811
    client.force_login(utente)
    fino_al_riepilogo(client)
    risposta = client.post(INVIO, {"accetto": "on"})
    assert "maggiorenne" in risposta.context["form"].errors
    assert client.post(INVIO, {"accetto": "on", "maggiorenne": "on"}).status_code == 302
    utente.refresh_from_db()
    assert utente.maggiore_eta == MaggioreEta.DICHIARATA
    fino_al_riepilogo(client)
    assert "maggiorenne" not in client.get(INVIO).context["form"].fields


@pytest.mark.parametrize("prima_della_casella", [False, True])
def test_richiesta_senza_account(client, dati, prima_della_casella):  # noqa: F811
    compila(client)
    richiesta = RichiestaDaConfermare.objects.get()
    assert richiesta.dati["maggiorenne"] is True
    if prima_della_casella:
        del richiesta.dati["maggiorenne"]
        richiesta.save()
    assert richieste_da_confermare.valida(richiesta.token)
    client.post(reverse("prenotazioni:conferma_richiesta", args=[richiesta.token]))
    attesa = "" if prima_della_casella else MaggioreEta.DICHIARATA
    assert User.objects.get(email="mario@example.org").maggiore_eta == attesa


def test_registrazione(client, dati):  # noqa: F811
    campi = {
        "email": "nuovo@example.org",
        "password1": "castagno-antico-42",
        "password2": "castagno-antico-42",
    }
    url = reverse("account_signup")
    assert "maggiorenne" in client.post(url, campi).context["form"].errors
    assert not User.objects.filter(email="nuovo@example.org").exists()
    client.post(url, {**campi, "maggiorenne": "on"})
    assert User.objects.get(email="nuovo@example.org").maggiore_eta == MaggioreEta.DICHIARATA


def test_informativa_collegata_solo_se_pubblicata(client, sito):
    pagina = PaginaContenuto.objects.get(slug=informativa.SLUG)
    assert not pagina.live and not pagina.show_in_menus
    registrazione = reverse("account_signup")
    for indirizzo in ("/", registrazione):
        assert "/informativa-privacy/" not in client.get(indirizzo).content.decode()
    pagina.get_latest_revision().publish()
    for indirizzo in ("/", registrazione):
        assert 'href="/informativa-privacy/"' in client.get(indirizzo).content.decode()
    passo_1(client)
    client.post(
        reverse("prenotazioni:nuova_passo", kwargs={"passo": 2}),
        {"tipo": "ACC", "arrivo": data(30), "partenza": data(33), "persone_acc": 20},
    )
    riepilogo = client.get(INVIO).content.decode()
    assert riepilogo.count('href="/informativa-privacy/"') == 2  # casella e piè di pagina
    assert client.get("/informativa-privacy/").status_code == 200
