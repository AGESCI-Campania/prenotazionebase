"""Ruolo tecnico di Sestante (D-37): apre solo la pagina Aggiornamenti."""

from unittest.mock import patch

import pytest
from allauth.account.internal.flows.login import (
    AUTHENTICATION_METHODS_SESSION_KEY,
    record_authentication,
)
from allauth.account.models import EmailAddress
from allauth.core.context import request_context
from allauth.socialaccount.internal.flows.login import complete_login
from allauth.socialaccount.models import SocialAccount, SocialLogin
from django.contrib.auth import get_user
from django.contrib.messages.storage.fallback import FallbackStorage
from django.db import IntegrityError, transaction
from django.test import RequestFactory
from django.urls import get_resolver, reverse

from tana.accounts import permessi
from tana.accounts.adapters import TanaAccountAdapter, TanaSocialAccountAdapter
from tana.accounts.models import Nomina, Ruolo, User
from tana.accounts.ruoli_timone import Persona, comunica
from tana.accounts.services import allinea_ruoli_globali, nomina, ruoli_attivi
from tana.aggiornamenti import services
from tana.aggiornamenti.models import ReleaseGitHub, RichiestaAggiornamento, StatoRichiesta
from tana.gestione.forms import NominaForm

from .test_ruoli_sso import sestante  # noqa: F401

pytestmark = pytest.mark.django_db
PAGINA = "/gestione/aggiornamenti/"


@pytest.fixture(autouse=True)
def _ambiente(sito, tmp_path, settings, monkeypatch, sestante):  # noqa: F811
    settings.AGGIORNAMENTI_DIR = tmp_path
    monkeypatch.setattr(services, "versione_installata", lambda: "0.1.0")
    r = ReleaseGitHub.corrente()
    r.versione = "v0.2.0"
    r.save()


@pytest.fixture
def tecnico(db):
    utente = User.objects.create_user("tecnico@example.org")
    allinea_ruoli_globali(utente, ["tecnici"])
    return utente


def accesso(client, utente, *, metodo="socialaccount", provider="sestante", secondi_fa=0):
    """Registra nella sessione come e quando la persona è entrata, come fa allauth."""
    richiesta = RequestFactory().get(PAGINA)
    richiesta.session = client.session
    richiesta.session.pop(AUTHENTICATION_METHODS_SESSION_KEY, None)
    record_authentication(richiesta, utente, metodo, provider=provider)
    richiesta.session[AUTHENTICATION_METHODS_SESSION_KEY][0]["at"] -= secondi_fa
    richiesta.session.save()


def avvia(client):
    client.post(PAGINA, {"azione": "aggiorna", "versione": "v0.2.0"})
    return RichiestaAggiornamento.objects.exists()


def test_ruolo_dal_gruppo_e_revocato_senza(tecnico):
    assert ruoli_attivi(tecnico) == {Ruolo.TECNICO}
    allinea_ruoli_globali(tecnico, ["tecnici", "segreteria"])  # si somma
    assert ruoli_attivi(tecnico) == {Ruolo.TECNICO, Ruolo.SEGRETERIA}
    allinea_ruoli_globali(tecnico, ["segreteria"])
    assert ruoli_attivi(tecnico) == {Ruolo.SEGRETERIA}


def test_nessuno_lo_assegna_da_tana(tecnico, client):
    with pytest.raises(ValueError, match="Sestante"):
        nomina(tecnico, Ruolo.TECNICO)
    segreteria = User.objects.create_user("segreteria@example.org")
    nomina(segreteria, Ruolo.SEGRETERIA)
    assegnabili = permessi.ruoli_assegnabili(segreteria)
    assert assegnabili == set(Ruolo.values) - {Ruolo.TECNICO}
    dati = {"email": "altro@example.org", "ruolo": Ruolo.TECNICO}
    assert not NominaForm(dati, assegnabili=assegnabili).is_valid()
    client.force_login(segreteria)
    client.post(reverse("gestione:utenti"), dati)
    client.post(reverse("gestione:utenti"), {"revoca": Nomina.objects.get(utente=tecnico).pk})
    assert Nomina.objects.filter(ruolo=Ruolo.TECNICO, attiva=True).count() == 1


def test_neanche_dall_admin_django(tecnico, client):
    with pytest.raises(IntegrityError), transaction.atomic():
        Nomina.objects.create(utente=tecnico, ruolo=Ruolo.TECNICO)
    client.force_login(User.objects.create_superuser("emergenza@example.org", "prova"))
    with patch("tana.accounts.middleware.mfa_obbligatoria", return_value=False):
        risposta = client.get(reverse("admin:accounts_user_change", args=[tecnico.pk]))
    assert risposta.status_code == 200
    nomine = next(f for f in risposta.context["inline_admin_formsets"]).formset
    assert nomine.initial_form_count() == 0  # la nomina di Sestante non si tocca da qui
    scelte = {v for v, _ in nomine.empty_form.fields["ruolo"].choices}
    assert Ruolo.PATTUGLIA in scelte and Ruolo.TECNICO not in scelte


def _indirizzi_gestione():
    gestione = get_resolver().namespace_dict["gestione"][1]
    for schema in gestione.reverse_dict.getlist("aggiornamenti") or [None]:
        assert schema is not None
    nomi = {n for n in gestione.reverse_dict if isinstance(n, str)}
    for nome in sorted(nomi):
        forme = gestione.reverse_dict.getlist(nome)[0][0]
        modello, parametri = forme[0]
        valori = {p: "conferma" if p == "azione" else "1" for p in parametri}
        yield nome, "/gestione/" + modello % valori


def test_solo_la_pagina_aggiornamenti(tecnico, client):
    client.force_login(tecnico)
    accesso(client, tecnico)
    provati = 0
    for nome, indirizzo in _indirizzi_gestione():
        for metodo in (client.get, client.post):
            risposta = metodo(indirizzo)
            if nome == "aggiornamenti":
                assert risposta.status_code in (200, 302)
            elif nome == "cruscotto":
                assert (risposta.status_code, risposta.url) == (302, PAGINA)
            else:
                # 405: il metodo si controlla prima del permesso
                assert risposta.status_code in (403, 405), (nome, metodo, risposta.status_code)
            provati += 1
    assert provati > 20
    for altro in ("/cms/", "/django-admin/"):
        risposta = client.get(altro)
        assert risposta.status_code in (302, 403) and risposta.get("Location", "") != altro
    assert not permessi.vede_info_interne(tecnico)


def test_pagina_senza_dati_di_altri(tecnico, client):
    admin = User.objects.create_user("capo-base@example.org")
    nomina(admin, Ruolo.AMMINISTRATORE)
    RichiestaAggiornamento.objects.create(
        versione="v0.1.0",
        versione_partenza="0.0.9",
        richiesta_da=admin,
        richiesta_da_email=admin.email,
        stato=StatoRichiesta.COMPLETATO,
    )
    client.force_login(tecnico)
    accesso(client, tecnico)
    risposta = client.get(PAGINA)
    pagina = risposta.content.decode()
    assert risposta.context["contatori"] == {}
    assert "0.0.9" in pagina and admin.email not in pagina
    assert f'href="{PAGINA}"' in pagina
    for voce in (
        "elenco=",
        "/gestione/listini/",
        "/gestione/utenti/",
        "/gestione/export/",
        "/cms/",
    ):
        assert voce not in pagina
    client.force_login(admin)
    pagina = client.get(PAGINA).content.decode()
    assert admin.email in pagina and "elenco=" in pagina and "/gestione/listini/" in pagina


def test_arriva_agli_aggiornamenti(tecnico, client, rf):
    richiesta = rf.get("/")
    richiesta.user = tecnico
    assert TanaAccountAdapter().get_login_redirect_url(richiesta) == PAGINA
    client.force_login(tecnico)
    assert client.get("/?pwa=1").url == PAGINA
    assert f'href="{PAGINA}"' in client.get("/listino/").content.decode()
    allinea_ruoli_globali(tecnico, ["tecnici", "segreteria"])
    assert TanaAccountAdapter().get_login_redirect_url(richiesta) == "/"
    assert client.get("/?pwa=1").url == "/gestione/"


def test_redazione_e_tecnico_arriva_alla_home(tecnico, client, rf):
    nomina(tecnico, Ruolo.REDAZIONE)
    richiesta = rf.get("/")
    richiesta.user = tecnico
    assert TanaAccountAdapter().get_login_redirect_url(richiesta) == "/"
    client.force_login(tecnico)
    accesso(client, tecnico)
    assert client.get("/?pwa=1").url == reverse("prenotazioni:elenco")
    assert client.get(PAGINA).status_code == 200


def entra(client, email, gruppi, *, next_url=None):
    """Login completo con Sestante, come dopo il ritorno dal callback."""
    richiesta = RequestFactory().get("/accounts/oidc/sestante/login/callback/")
    richiesta.session = client.session
    richiesta.user = get_user(client)
    richiesta._messages = FallbackStorage(richiesta)
    conto = SocialAccount(
        provider="sestante",
        uid="x",
        extra_data={"userinfo": {"email": email, "groups": gruppi}},
    )
    sociallogin = SocialLogin(
        user=User(email=email),
        account=conto,
        email_addresses=[EmailAddress(email=email, verified=True, primary=True)],
        provider=TanaSocialAccountAdapter().get_provider(richiesta, "sestante"),
    )
    sociallogin.state = {"process": "login"} | ({"next": next_url} if next_url else {})
    with request_context(richiesta):
        return complete_login(richiesta, sociallogin)


def test_primo_accesso_arriva_agli_aggiornamenti(client):
    assert entra(client, "nuovo@example.org", ["tecnici"]).url == PAGINA


def test_avvia_e_annulla_dopo_la_conferma_con_sestante(tecnico, client):
    client.force_login(tecnico)
    accesso(client, tecnico, secondi_fa=600)
    pagina = client.get(PAGINA).content.decode()
    assert f"/accounts/oidc/sestante/login/?next={PAGINA}" in pagina
    assert not avvia(client)
    for metodo in ("password", "mfa", "code"):  # non rileggono i gruppi
        accesso(client, tecnico, metodo=metodo, provider=None)
        assert not avvia(client)
    accesso(client, tecnico)
    assert avvia(client)
    # Anche per annullare serve la conferma: con una vecchia o di altro tipo la richiesta resta
    for vecchia in ({"secondi_fa": 600}, {"metodo": "password", "provider": None}):
        accesso(client, tecnico, **vecchia)
        client.post(PAGINA, {"azione": "annulla"})
        assert RichiestaAggiornamento.objects.get().stato == StatoRichiesta.IN_ATTESA
    accesso(client, tecnico, secondi_fa=600)
    pagina = client.get(PAGINA).content.decode()
    assert "Annulla la richiesta" in pagina
    assert f"/accounts/oidc/sestante/login/?next={PAGINA}" in pagina
    accesso(client, tecnico)
    assert "conferma la tua identità" not in client.get(PAGINA).content.decode()
    client.post(PAGINA, {"azione": "annulla"})
    richiesta = RichiestaAggiornamento.objects.get()
    assert richiesta.stato == StatoRichiesta.ANNULLATO and "@" not in richiesta.messaggio


def test_conferma_rilegge_i_gruppi(tecnico, client):
    """Chi ha perso il gruppo perde il ruolo nel momento in cui conferma l'identità."""
    SocialAccount.objects.create(user=tecnico, provider="sestante", uid="x")
    client.force_login(tecnico)
    assert entra(client, tecnico.email, [], next_url=PAGINA).url == PAGINA
    assert ruoli_attivi(tecnico) == set()
    client.force_login(tecnico)  # il login ha chiuso la sessione di prima
    accesso(client, tecnico)
    assert client.get(PAGINA).status_code == 403
    assert client.post(PAGINA, {"azione": "aggiorna", "versione": "v0.2.0"}).status_code == 403
    assert not RichiestaAggiornamento.objects.exists()


def test_superutente_conferma_anche_senza_sestante(client):
    utente = User.objects.create_superuser("emergenza@example.org", "password-di-prova")
    richiesta = RequestFactory().get(PAGINA)
    client.force_login(utente)
    accesso(client, utente, metodo="mfa", provider=None)
    richiesta.session, richiesta.user = client.session, utente
    assert services.autenticazione_recente(richiesta)


def test_comunicato_a_timone(tecnico):
    voce = comunica([Persona("x", tecnico.email)])["persone"][0]
    assert [(r["codice"], r["origine"]) for r in voce["ruoli"]] == [("TECNICO", "sestante")]
