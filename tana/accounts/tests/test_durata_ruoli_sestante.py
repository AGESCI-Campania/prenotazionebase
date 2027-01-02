"""Durata dei ruoli globali di Sestante (D-38): 4 ore nella sessione, 30 giorni senza letture."""

import datetime
import importlib

import pytest
from allauth.socialaccount.models import SocialAccount
from django.apps import apps
from django.contrib.auth import authenticate
from django.contrib.auth.models import Group
from django.contrib.messages import get_messages
from django.core import mail
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from wagtail.documents.models import Document
from wagtail.models import Collection, CollectionViewRestriction, PageViewRestriction

from tana.accounts import permessi
from tana.accounts.models import Nomina, Ruolo, User
from tana.accounts.ruoli_timone import Persona, comunica
from tana.accounts.services import (
    allinea_ruoli_globali,
    nomina,
    ruoli_attivi,
    ruoli_validi,
    sospendi_ruoli_globali,
)
from tana.core.management.commands.scheduler import SCADENZE
from tana.prenotazioni.notifiche import destinatari_gestione
from tana.sito.models import HomePage, PaginaContenuto

from .test_ruoli_sso import sestante  # noqa: F401
from .test_ruolo_tecnico import accesso, entra

pytestmark = pytest.mark.django_db

CRUSCOTTO = "/gestione/"
SESTANTE = "/accounts/oidc/sestante/login/"
ORA = 3600
GRUPPI = {
    Ruolo.AMMINISTRATORE: "admin-multipiattaforma",
    Ruolo.SEGRETERIA: "segreteria",
    Ruolo.TECNICO: "tecnici",
}


@pytest.fixture(autouse=True)
def _limite_di_tentativi():
    """Gli accessi sbagliati di queste prove non devono contare per le altre (limite di allauth)."""
    cache.clear()
    yield
    cache.clear()


def con_ruolo(ruolo, email="globale@example.org"):
    utente = User.objects.create_user(email, "Password-di-prova-1")
    allinea_ruoli_globali(utente, [GRUPPI[ruolo]])
    return utente


def non_letto_da(utente, giorni):
    utente.nomine.filter(da_sso=True).update(
        confermata_il=timezone.now() - datetime.timedelta(days=giorni)
    )


@pytest.fixture
def admin(dati_iniziali, client):
    utente = con_ruolo(Ruolo.AMMINISTRATORE)
    client.force_login(utente)
    return utente


# --- Sessione: 4 ore ---------------------------------------------------------------------


@pytest.mark.parametrize("ruolo", list(GRUPPI))
@pytest.mark.parametrize(
    ("ore", "passa"), [(0, True), (2.9, True), (3.1, False), (4.1, False), (200, False)]
)
def test_aprire_una_pagina(dati_iniziali, client, ruolo, ore, passa):
    utente = con_ruolo(ruolo)
    client.force_login(utente)
    accesso(client, utente, secondi_fa=ore * ORA)
    pagina = "/gestione/aggiornamenti/" if ruolo == Ruolo.TECNICO else CRUSCOTTO
    risposta = client.get(pagina)
    if passa:
        assert risposta.status_code == 200
    else:
        assert risposta.status_code == 302 and risposta.url.startswith(SESTANTE)


def test_torna_alla_stessa_pagina(admin, client):
    accesso(client, admin, secondi_fa=5 * ORA)
    url = client.get("/gestione/prenotazioni/?stato=RICHIESTA").url
    assert url == SESTANTE + "?next=%2Fgestione%2Fprenotazioni%2F%3Fstato%3DRICHIESTA"


@pytest.mark.parametrize(
    "metodo", [{"metodo": "password", "provider": None}, {"provider": "altro"}, None]
)
def test_altri_metodi_non_danno_il_ruolo(admin, client, metodo):
    if metodo is not None:
        accesso(client, admin, **metodo)
    assert client.get(CRUSCOTTO).url.startswith(SESTANTE)
    assert client.get("/cms/").url.startswith(SESTANTE)


def test_invio_di_un_modulo(admin, client):
    """Fra 3 e 4 ore si invia ancora; dopo non si salva niente e si torna alla pagina."""
    dati = {"email": "nuova@example.org", "ruolo": Ruolo.PATTUGLIA}
    accesso(client, admin, secondi_fa=3.5 * ORA)
    assert client.post("/gestione/utenti/", dati).url == "/gestione/utenti/"
    assert Nomina.objects.filter(utente__email="nuova@example.org").exists()

    accesso(client, admin, secondi_fa=4.1 * ORA)
    dati["email"] = "altra@example.org"
    risposta = client.post(
        "/gestione/utenti/", dati, headers={"referer": "http://testserver/gestione/utenti/?a=1"}
    )
    assert risposta.url == SESTANTE + "?next=%2Fgestione%2Futenti%2F%3Fa%3D1"
    assert any("non sono stati salvati" in str(m) for m in get_messages(risposta.wsgi_request))
    assert not User.objects.filter(email="altra@example.org").exists()
    fuori = client.post("/gestione/utenti/", dati, headers={"referer": "https://evil.example/x"})
    assert fuori.url == SESTANTE + "?next=%2Fgestione%2F"
    doppia = client.post(
        "/gestione/utenti/", dati, headers={"referer": "http://testserver//evil.example/x"}
    )
    assert doppia.url == SESTANTE + "?next=%2Fgestione%2F"


@pytest.mark.parametrize(
    "intestazioni",
    [
        {},
        {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"},
        # Pagina chiesta dal service worker, misurata con Chromium e WebKit
        {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "empty", "Accept": "text/html,*/*;q=0.8"},
    ],
)
@pytest.mark.parametrize("ore", [3.5, 5])
def test_ogni_apertura_di_pagina_porta_a_sestante(admin, client, intestazioni, ore):
    accesso(client, admin, secondi_fa=ore * ORA)
    for pagina in (CRUSCOTTO, "/cms/"):
        assert client.get(pagina, headers=intestazioni).url.startswith(SESTANTE)


def test_richieste_degli_script(admin, client):
    script = {"Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}
    accesso(client, admin, secondi_fa=3.5 * ORA)
    assert client.get(CRUSCOTTO, headers=script).status_code == 200
    riquadro = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "iframe"}  # anteprima dell'editor
    assert client.get("/cms/", headers=riquadro).status_code == 200
    accesso(client, admin, secondi_fa=4.1 * ORA)
    assert client.get(CRUSCOTTO, headers=script).status_code == 403
    assert client.get("/cms/", headers=riquadro).status_code == 403
    assert client.post("/cms/pages/", headers=script).status_code == 403


def test_permessi_spenti_ovunque_nella_sessione(admin, client):
    accesso(client, admin, secondi_fa=4.1 * ORA)
    utente = client.get("/listino/").wsgi_request.user
    assert ruoli_attivi(utente) == set() and ruoli_validi(utente) == {Ruolo.AMMINISTRATORE}
    assert not permessi.e_amministrazione(utente) and not permessi.ruoli_assegnabili(utente)
    assert not utente.has_perm("wagtailadmin.access_admin")
    # Il menu resta: porta alla gestione passando da Sestante
    assert permessi.pagina_gestione(permessi.con_ruoli_sestante(utente)) == "gestione:cruscotto"
    assert not permessi.e_amministrazione(utente)  # la copia non cambia l'originale

    accesso(client, admin)
    utente = client.get("/listino/").wsgi_request.user
    assert permessi.e_amministrazione(utente) and utente.has_perm("wagtailadmin.access_admin")


def test_app_installata_e_menu(sito, admin, client):
    accesso(client, admin, secondi_fa=5 * ORA)
    assert client.get("/?pwa=1").url == CRUSCOTTO
    assert reverse("gestione:cruscotto") in client.get("/listino/").content.decode()


def test_documenti_delle_prenotazioni(admin, client):
    """Fuori dalla gestione si ripassa da Sestante solo se la lettura è vecchia."""
    pagina = reverse("prenotazioni:ricevuta", kwargs={"numero": "2027-9999", "pk": 1})
    accesso(client, admin, secondi_fa=5 * ORA)
    assert client.get(pagina).url.startswith(SESTANTE)
    accesso(client, admin)
    assert client.get(pagina).status_code == 404


def test_rientro_senza_cicli(sestante, admin, client):  # noqa: F811
    SocialAccount.objects.create(user=admin, provider="sestante", uid="x")
    accesso(client, admin, secondi_fa=5 * ORA)
    assert client.get(CRUSCOTTO).status_code == 302
    client.force_login(admin)
    assert entra(client, admin.email, [], next_url=CRUSCOTTO).url == CRUSCOTTO
    client.force_login(admin)
    accesso(client, admin)
    assert client.get(CRUSCOTTO).status_code == 403


def test_ruoli_locali_e_superutente_invariati(dati_iniziali, client):
    locale = User.objects.create_user("locale@example.org")
    nomina(locale, Ruolo.RESPONSABILE)
    client.force_login(locale)
    accesso(client, locale, secondi_fa=300 * ORA)
    assert client.get(CRUSCOTTO).status_code == 200
    assert client.get("/cms/").status_code == 200

    emergenza = User.objects.create_superuser("emergenza@example.org", "prova")
    allinea_ruoli_globali(emergenza, ["tecnici"])
    client.force_login(emergenza)
    accesso(client, emergenza, metodo="password", provider=None, secondi_fa=300 * ORA)
    assert "sestante" not in (client.get(CRUSCOTTO).headers.get("Location") or "")
    assert permessi.e_amministrazione(emergenza)


def test_ruolo_locale_resta_se_quello_globale_scade(admin, client):
    nomina(admin, Ruolo.PATTUGLIA)
    accesso(client, admin, secondi_fa=5 * ORA)
    utente = client.get("/listino/").wsgi_request.user
    assert ruoli_attivi(utente) == {Ruolo.PATTUGLIA}


@pytest.fixture
def per_gruppo(sito, admin, settings, tmp_path):
    """Una pagina e un documento riservati al gruppo Amministratore."""
    settings.MEDIA_ROOT = tmp_path
    # Wagtail serve il file dal disco: l'archivio in memoria dei test non ha un percorso vero
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    }
    gruppo = Group.objects.get(name=Ruolo.AMMINISTRATORE.label)
    allinea_ruoli_globali(admin, ["admin-multipiattaforma"])
    pagina = PaginaContenuto(title="Riservata", slug="riservata-al-gruppo")
    HomePage.objects.get().add_child(instance=pagina)
    limite = PageViewRestriction.objects.create(page=pagina, restriction_type="groups")
    limite.groups.add(gruppo)
    raccolta = Collection.get_first_root_node().add_child(name="Riservata")
    limite = CollectionViewRestriction.objects.create(
        collection=raccolta, restriction_type="groups"
    )
    limite.groups.add(gruppo)
    documento = Document.objects.create(
        title="Prova", file=ContentFile(b"prova", "prova.txt"), collection=raccolta
    )
    return pagina.url, documento.url


def test_pagine_e_documenti_per_gruppo(per_gruppo, admin, client):
    for indirizzo in per_gruppo:
        accesso(client, admin)
        assert client.get(indirizzo).status_code == 200
        accesso(client, admin, secondi_fa=5 * ORA)
        assert client.get(indirizzo).url.startswith(SESTANTE)
        assert client.get(indirizzo, headers={"Sec-Fetch-Mode": "cors"}).status_code == 403
        # Il ruolo locale uguale non scade
        locale = User.objects.filter(email="locale@example.org").first()
        locale = locale or User.objects.create_user("locale@example.org")
        nomina(locale, Ruolo.AMMINISTRATORE)
        client.force_login(locale)
        assert client.get(indirizzo).status_code == 200
        client.force_login(admin)


# --- Sospensione: 30 giorni --------------------------------------------------------------


def _ruoli_a_timone(utente):
    return comunica([Persona("uid", utente.email)])["persone"][0]["ruoli"]


def test_sospeso_dopo_30_giorni(admin, client):
    non_letto_da(admin, 29)
    assert sospendi_ruoli_globali() == 0
    assert ruoli_validi(admin) == {Ruolo.AMMINISTRATORE}
    assert admin.email in destinatari_gestione() and _ruoli_a_timone(admin)

    non_letto_da(admin, 31)
    assert ruoli_validi(admin) == set() and _ruoli_a_timone(admin) == []
    assert not User.objects.get(pk=admin.pk).has_perm("wagtailadmin.access_admin")
    assert admin.email not in destinatari_gestione()  # anche prima dello scheduler
    assert sospendi_ruoli_globali() == 1 and sospendi_ruoli_globali() == 0
    assert admin.email not in destinatari_gestione()
    assert not admin.groups.exists() and sospendi_ruoli_globali in SCADENZE

    # La pagina rimanda a Sestante e il nuovo accesso riattiva tutto
    accesso(client, admin, secondi_fa=31 * 24 * ORA)
    assert client.get(CRUSCOTTO).url.startswith(SESTANTE)
    allinea_ruoli_globali(admin, ["admin-multipiattaforma"])
    assert ruoli_validi(admin) == {Ruolo.AMMINISTRATORE}
    assert admin.email in destinatari_gestione() and _ruoli_a_timone(admin)
    assert admin.nomine.count() == 1


def test_sospensione_non_tocca_i_ruoli_locali(admin):
    nomina(admin, Ruolo.AMMINISTRATORE)
    nomina(admin, Ruolo.REDAZIONE)
    non_letto_da(admin, 31)
    sospendi_ruoli_globali()
    assert ruoli_validi(admin) == {Ruolo.AMMINISTRATORE, Ruolo.REDAZIONE}
    assert admin.groups.count() == 2


@pytest.mark.parametrize("giorni", [0, 31, 400])
@pytest.mark.parametrize("ruolo", list(GRUPPI))
def test_protezioni_restano_con_il_ruolo_sospeso(dati_iniziali, client, rf, ruolo, giorni):
    """La sospensione toglie permessi, mai protezioni: niente password, né login né recupero."""
    utente = con_ruolo(ruolo)
    non_letto_da(utente, giorni)
    sospendi_ruoli_globali()
    utente = User.objects.get(pk=utente.pk)
    utente.ruoli_sestante_in_sessione = False  # anche scaduto nella sessione
    assert permessi.solo_sso(utente)
    richiesta = rf.post("/accounts/login/")
    for credenziali in ({"username": utente.email}, {"email": utente.email}):
        assert authenticate(richiesta, password="Password-di-prova-1", **credenziali) is None
    client.post("/accounts/login/", {"login": utente.email, "password": "Password-di-prova-1"})
    assert "_auth_user_id" not in client.session


def test_senza_ruolo_la_password_torna_a_valere(dati_iniziali, rf):
    utente = con_ruolo(Ruolo.SEGRETERIA)
    allinea_ruoli_globali(utente, [])
    assert authenticate(rf.post("/"), username=utente.email, password="Password-di-prova-1")


def test_utenti_mostra_il_ruolo_sospeso(admin, client):
    con_ruolo(Ruolo.SEGRETERIA, "altra@example.org")
    accesso(client, admin)
    testo = "sospeso fino al prossimo accesso con Sestante"
    assert testo not in client.get("/gestione/utenti/").content.decode()
    non_letto_da(User.objects.get(email="altra@example.org"), 31)
    assert client.get("/gestione/utenti/").content.decode().count(testo) == 1
    assert not mail.outbox


def test_migrazione_conta_dall_ultimo_accesso(admin):
    vecchio = timezone.now() - datetime.timedelta(days=90)
    mai = con_ruolo(Ruolo.SEGRETERIA, "mai@example.org")
    User.objects.filter(pk=admin.pk).update(last_login=vecchio)
    Nomina.objects.filter(Q(utente=admin) | Q(utente=mai)).update(confermata_il=None)
    migrazione = importlib.import_module("tana.accounts.migrations.0009_durata_ruoli_sestante")
    migrazione.conferma_iniziale(apps, None)
    assert admin.nomine.get().confermata_il == vecchio and admin.nomine.get().sospesa
    assert mai.nomine.get().confermata_il == mai.nomine.get().assegnata_il
