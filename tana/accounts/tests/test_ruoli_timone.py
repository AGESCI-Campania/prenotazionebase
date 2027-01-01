"""Ruoli comunicati a Timone (D-35, contratto INTEGRAZIONE-RUOLI.md v1, checklist § 8)."""

import json
import logging
from datetime import UTC, datetime

import pytest
from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from tana.accounts.checks import token_di_timone
from tana.accounts.models import Nomina, Ruolo, User
from tana.accounts.services import (
    allinea_ruoli_globali,
    dichiara_maggiore_eta,
    nomina,
    revoca,
)
from tana.core.models import Manutenzione

pytestmark = pytest.mark.django_db

URL = "/api/integrazioni/v1/ruoli"
TOKEN = "t" * 32


@pytest.fixture(autouse=True)
def token(settings):
    settings.TIMONE_RUOLI_TOKEN = TOKEN


def adulto(email="capo@example.org", uid=None, provider="sestante"):
    utente = User.objects.create_user(email)
    dichiara_maggiore_eta(utente)
    if uid:
        collega(utente, uid, provider)
    return utente


def collega(utente, uid, provider="sestante"):
    SocialAccount.objects.create(user=utente, provider=provider, uid=uid)


def invia(client, corpo, autorizzazione=f"Bearer {TOKEN}"):
    intestazioni = {"authorization": autorizzazione} if autorizzazione is not None else {}
    if not isinstance(corpo, str | bytes):
        corpo = json.dumps(corpo)
    return client.post(URL, corpo, content_type="application/json", headers=intestazioni)


def chiedi(client, *persone):
    """`persone` come coppie (uid, email); restituisce le voci della risposta."""
    risposta = invia(client, {"persone": [{"uid": u, "email": e} for u, e in persone]})
    assert risposta.status_code == 200, risposta.content
    return risposta.json()["persone"]


def voce(uid, esito, per=None, attiva=None, ruoli=()):
    return {
        "uid": uid,
        "esito": esito,
        "riconosciuta_per": per,
        "attiva": attiva,
        "ruoli": list(ruoli),
    }


def ruolo(codice, origine="locale", dal=None):
    return {
        "codice": codice.value,
        "etichetta": codice.label,
        "origine": origine,
        "ambito": None,
        "dal": dal,
        "al": None,
    }


def assegnata_il(utente, quando):
    Nomina.objects.filter(utente=utente, da_sso=False).update(assegnata_il=quando)


# --- Riconoscimento e forma della risposta ----------------------------------------------


def test_indirizzo():
    assert reverse("ruoli_per_timone") == URL


def test_risposta_completa_nell_ordine_chiesto(client):
    primo = adulto("primo@example.org", uid="uid-1")
    nomina(primo, Ruolo.RESPONSABILE)
    # Le 23:30 UTC del 1° marzo in Italia sono già il 2
    assegnata_il(primo, datetime(2026, 3, 1, 23, 30, tzinfo=UTC))
    adulto("secondo@example.org")
    persone = [
        {"uid": "uid-2", "email": "SECONDO@Example.ORG"},
        {"uid": "uid-0", "email": "nessuno@example.org"},
        # Riconosciuto per uid anche se Timone ha un'altra email
        {"uid": "uid-1", "email": "nuova@example.org"},
    ]
    risposta = invia(client, {"persone": persone})
    assert risposta.status_code == 200
    assert risposta["Cache-Control"] == "no-store"
    dati = risposta.json()
    assert datetime.fromisoformat(dati.pop("generato_il")).utcoffset() is not None
    assert dati == {
        "versione": 1,
        "piattaforma": "tana",
        "persone": [
            voce("uid-2", "trovata", "email", True),
            voce("uid-0", "non_trovata"),
            voce(
                "uid-1",
                "trovata",
                "uid",
                True,
                [ruolo(Ruolo.RESPONSABILE, dal="2026-03-02")],
            ),
        ],
    }


def test_uid_restituito_come_ricevuto(client):
    assert chiedi(client, (" uid-1 ", "nessuno@example.org"))[0]["uid"] == " uid-1 "


def test_uid_di_un_altro_provider(client):
    utente = adulto(uid="uid-1", provider="google")
    assert chiedi(client, ("uid-1", "altra@example.org")) == [voce("uid-1", "non_trovata")]
    # Per email si trova: il collegamento con l'altro provider non la rende ambigua
    assert chiedi(client, ("uid-2", utente.email)) == [voce("uid-2", "trovata", "email", True)]


# --- Ruoli (in Tana non hanno scadenza: il caso «scaduto» del contratto non si applica) ---


def test_ruoli_locali_e_da_sestante(client):
    utente = adulto(uid="uid-1")
    nomina(utente, Ruolo.PATTUGLIA)
    nomina(utente, Ruolo.AMMINISTRATORE)
    assegnata_il(utente, datetime(2026, 5, 10, 12, 0, tzinfo=UTC))
    allinea_ruoli_globali(utente, ["admin-multipiattaforma", "segreteria"])
    assert chiedi(client, ("uid-1", utente.email))[0]["ruoli"] == [
        ruolo(Ruolo.AMMINISTRATORE, dal="2026-05-10"),
        ruolo(Ruolo.AMMINISTRATORE, "sestante"),
        ruolo(Ruolo.PATTUGLIA, dal="2026-05-10"),
        ruolo(Ruolo.SEGRETERIA, "sestante"),
    ]


def test_ruoli_revocati_assenti(client):
    utente = User.objects.create_user("capo@example.org")
    nomina(utente, Ruolo.PATTUGLIA)
    revoca(utente, Ruolo.PATTUGLIA)
    allinea_ruoli_globali(utente, ["segreteria"])
    allinea_ruoli_globali(utente, [])
    # Con un ruolo solo revocato Tana sa che è un adulto
    assert chiedi(client, ("uid-1", utente.email)) == [voce("uid-1", "trovata", "email", True)]


def test_maggiorenne_senza_ruoli(client):
    adulto(uid="uid-1")
    assert chiedi(client, ("uid-1", "capo@example.org")) == [voce("uid-1", "trovata", "uid", True)]


@pytest.mark.parametrize(("uid", "per"), [("uid-1", "uid"), ("uid-2", "email")])
def test_disattivato(client, uid, per):
    utente = adulto()
    if per == "uid":
        collega(utente, uid)
    nomina(utente, Ruolo.PATTUGLIA)
    utente.is_active = False
    utente.save(update_fields=["is_active"])
    assert chiedi(client, (uid, utente.email)) == [voce(uid, "trovata", per, False)]


# --- Ambigua ----------------------------------------------------------------------------


def test_ambigua_per_un_altro_uid(client):
    adulto(uid="uid-vecchio")
    assert chiedi(client, ("uid-nuovo", "capo@example.org")) == [voce("uid-nuovo", "ambigua")]


def test_ambigua_per_due_account_con_la_stessa_email(client):
    adulto("doppio@example.org")
    adulto("Doppio@example.org")
    assert chiedi(client, ("uid-1", "DOPPIO@example.org")) == [voce("uid-1", "ambigua")]


# --- Non trovata ------------------------------------------------------------------------


def superutente(email):
    utente = User.objects.create_superuser(email, "password-lunga-1")
    nomina(utente, Ruolo.AMMINISTRATORE)
    return utente


def tecnico(email):
    utente = User.objects.create_user(email, is_staff=True)
    dichiara_maggiore_eta(utente)
    return utente


def eta_ignota(email):
    return User.objects.create_user(email)


def eta_ignota_disattivato(email):
    return User.objects.create_user(email, is_active=False)


ESCLUSI = [superutente, tecnico, eta_ignota, eta_ignota_disattivato]


def test_nessun_account(client):
    assert chiedi(client, ("uid-1", "nessuno@example.org")) == [voce("uid-1", "non_trovata")]


@pytest.mark.parametrize("crea", ESCLUSI)
@pytest.mark.parametrize(
    ("collegato", "chiesto"),
    [
        ("uid-1", "uid-1"),  # per uid
        (None, "uid-1"),  # per email
        ("uid-vecchio", "uid-1"),  # l'esclusione vince su «ambigua»
    ],
)
def test_esclusi(client, crea, collegato, chiesto):
    utente = crea("escluso@example.org")
    if collegato:
        collega(utente, collegato)
    assert chiedi(client, (chiesto, utente.email)) == [voce(chiesto, "non_trovata")]


@pytest.mark.parametrize("crea", ESCLUSI)
def test_un_escluso_fra_due_con_la_stessa_email(client, crea):
    adulto("doppio@example.org")
    crea("Doppio@example.org")
    assert chiedi(client, ("uid-1", "doppio@example.org")) == [voce("uid-1", "non_trovata")]


def test_email_mai_verificata_senza_ruoli(client):
    utente = adulto()
    indirizzo = EmailAddress.objects.create(user=utente, email="Capo@example.org", verified=False)
    assert chiedi(client, ("uid-1", utente.email)) == [voce("uid-1", "non_trovata")]
    indirizzo.verified = True
    indirizzo.save()
    assert chiedi(client, ("uid-1", utente.email)) == [voce("uid-1", "trovata", "email", True)]


# --- Accesso ed errori ------------------------------------------------------------------


UNA = {"persone": [{"uid": "uid-segreto", "email": "segreta@example.org"}]}


@pytest.mark.parametrize("configurato", ["", "t" * 31])
def test_404_senza_token_valido_in_configurazione(client, settings, configurato):
    settings.TIMONE_RUOLI_TOKEN = configurato
    assert invia(client, UNA, f"Bearer {configurato}").status_code == 404


@pytest.mark.parametrize(
    "autorizzazione",
    [None, "", "Bearer", f"Bearer {'x' * 32}", f"Bearer {TOKEN}x", f"Token {TOKEN}", TOKEN],
)
def test_401(client, autorizzazione):
    risposta = invia(client, UNA, autorizzazione)
    assert risposta.status_code == 401
    assert risposta["WWW-Authenticate"] == "Bearer"
    assert "segret" not in risposta.content.decode()


def test_405_con_get(client):
    risposta = client.get(URL, headers={"authorization": f"Bearer {TOKEN}"})
    assert risposta.status_code == 405
    assert risposta["Allow"] == "POST"


def persone(*voci):
    return {"persone": list(voci)}


BUONA = UNA["persone"][0]


def tante(quante):
    return persone(*({"uid": f"uid-{n}", "email": f"p{n}@example.org"} for n in range(quante)))


@pytest.mark.parametrize(
    "corpo",
    [
        pytest.param('{"persone": [segreta@example.org', id="json-non-valido"),
        pytest.param(b"\xff\xfe\xff", id="non-testo"),
        pytest.param("", id="vuoto"),
        pytest.param([BUONA], id="non-oggetto"),
        pytest.param({}, id="persone-assente"),
        pytest.param(persone(), id="persone-vuoto"),
        pytest.param({"persone": BUONA}, id="persone-non-elenco"),
        pytest.param(persone("segreta@example.org"), id="persona-non-oggetto"),
        pytest.param(tante(101), id="oltre-100"),
        pytest.param(persone(BUONA, BUONA), id="uid-ripetuti"),
        pytest.param(persone({"email": "segreta@example.org"}), id="uid-mancante"),
        pytest.param(persone({"uid": "uid-segreto"}), id="email-mancante"),
        pytest.param(persone(BUONA | {"uid": ""}), id="uid-vuoto"),
        pytest.param(persone(BUONA | {"email": "  "}), id="email-vuota"),
        pytest.param(persone(BUONA | {"uid": 7}), id="uid-non-testo"),
        pytest.param(persone(BUONA | {"email": None}), id="email-non-testo"),
        pytest.param(persone(BUONA | {"uid": "uid-segreto\0"}), id="nul-in-uid"),
        pytest.param(persone(BUONA | {"email": "segreta\0@example.org"}), id="nul-in-email"),
    ],
)
def test_422(client, corpo):
    risposta = invia(client, corpo)
    assert risposta.status_code == 422
    assert "segret" not in risposta.content.decode()


def test_cento_persone_accettate(client):
    risposta = invia(client, tante(100))
    assert risposta.status_code == 200
    assert len(risposta.json()["persone"]) == 100


def test_senza_csrf_e_senza_cookie():
    client = Client(enforce_csrf_checks=True)
    risposta = invia(client, UNA)
    assert risposta.status_code == 200
    assert not risposta.cookies


def test_503_in_manutenzione(client):
    stato = Manutenzione.corrente()
    stato.attiva = True
    stato.save()
    assert invia(client, UNA).status_code == 503


# --- Query, log e controllo della configurazione ----------------------------------------


def test_numero_di_query_costante(client):
    chieste = []
    for n in range(100):
        # Metà riconosciute per uid, metà per email
        utente = adulto(f"p{n}@example.org", uid=f"uid-{n}" if n % 2 == 0 else None)
        nomina(utente, Ruolo.PATTUGLIA)
        chieste.append((f"uid-{n}", utente.email))

    def query(quali):
        with CaptureQueriesContext(connection) as eseguite:
            voci = chiedi(client, *quali)
        assert all(v["esito"] == "trovata" and v["ruoli"] for v in voci)
        return len(eseguite)

    assert query(chieste[:1]) == query(chieste[1:2]) == query(chieste)


def test_nel_log_i_numeri_ma_non_le_persone(client, caplog):
    adulto("segreta@example.org", uid="uid-segreto")
    with caplog.at_level(logging.INFO, logger="tana.ruoli_timone"):
        chiedi(
            client,
            ("uid-segreto", "segreta@example.org"),
            ("uid-ignoto", "ignota@example.org"),
        )
    messaggi = [r.getMessage() for r in caplog.records if r.name == "tana.ruoli_timone"]
    assert messaggi == ["Ruoli per Timone: 2 persone chieste, 1 trovate"]
    for dato in ("uid-segreto", "uid-ignoto", "segreta@", "ignota@"):
        assert dato not in caplog.text


@pytest.mark.parametrize(
    ("configurato", "avvisi"), [("", []), ("t" * 31, ["tana.W001"]), (TOKEN, [])]
)
def test_avviso_sul_token_corto(settings, configurato, avvisi):
    settings.TIMONE_RUOLI_TOKEN = configurato
    assert [a.id for a in token_di_timone(None)] == avvisi
