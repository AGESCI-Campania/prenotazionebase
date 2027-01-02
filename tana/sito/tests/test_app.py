"""App installabile (D-22): manifest, voci e inviti, pagina di avvio, file su iPhone."""

import re

import pytest
from django.conf import settings
from django.urls import reverse

from tana.aggiornamenti.services import versione_installata

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _dati(dati, sito):
    pass


def test_avvio_secondo_chi_apre(client, richiedente, pattuglia):
    avvio = client.get("/manifest.webmanifest").json()["start_url"]
    assert avvio == "/?pwa=1"  # identifica le app già installate: non si cambia
    assert client.get(avvio).status_code == 200
    client.force_login(richiedente)
    assert client.get(avvio).url == reverse("prenotazioni:elenco")
    assert client.get("/").status_code == 200  # la home resta raggiungibile
    client.force_login(pattuglia)
    assert client.get(avvio).url == reverse("gestione:cruscotto")


def test_voce_per_tutti_e_invito_solo_dove_previsto(client, pattuglia):
    html = client.get("/").content.decode()
    assert html.count("data-installa-app") == 2  # menu del telefono e piè di pagina
    assert 'id="installa-app"' in html and 'id="file-app"' in html
    for pubblica in ("/", reverse("listino"), reverse("account_signup")):
        assert "data-app-invito" not in client.get(pubblica).content.decode()
    assert client.get(reverse("account_login")).content.decode().count("data-app-invito ") == 1
    client.force_login(pattuglia)
    cruscotto = client.get(reverse("gestione:cruscotto")).content.decode()
    assert "tana-sidebar__pulsante" in cruscotto
    for nome in ("gestione:cruscotto", "gestione:calendario", "prenotazioni:elenco", "listino"):
        assert client.get(reverse(nome)).content.decode().count("data-app-invito ") == 1
    assert client.get("/").content.decode().count("data-app-invito ") == 1


def test_nome_dell_app(client):
    assert client.get("/manifest.webmanifest").json()["short_name"] == "Base Gianni Sabatino"
    html = client.get("/").content.decode()
    assert 'name="apple-mobile-web-app-title" content="Base Gianni Sabatino"' in html


def test_versioni_nel_pie_di_pagina_solo_dopo_l_accesso(client, richiedente):
    html = client.get("/").content.decode()
    assert "data-versione-server" not in html and "versione.js" not in html
    assert versione_installata() not in html
    risposta = client.get(reverse("versione"))
    assert risposta.status_code == 401 and risposta.json() == {}

    client.force_login(richiedente)
    html = client.get("/").content.decode()
    assert f"data-versione-app>{versione_installata()}<" in html and "versione.js" in html
    assert f'data-versione-server="/versione/">{versione_installata()}<' in html
    assert "data-versione-aggiorna hidden" in html
    risposta = client.get(reverse("versione"))
    assert risposta.json() == {"versione": versione_installata()}
    assert risposta["Cache-Control"] == "no-store"


def test_export_riconosciuto_come_file(client, pattuglia):
    client.force_login(pattuglia)
    assert "data-file" in client.get(reverse("gestione:export")).content.decode()


@pytest.mark.parametrize(
    ("indirizzo", "atteso"),
    [
        (reverse("prenotazioni:documento", args=["T-2026-001", "preventivo"]), True),
        (reverse("prenotazioni:ricevuta", args=["T-2026-001", 4]), True),
        (reverse("wagtaildocs_serve", args=[3, "regolamento.pdf"]), True),
        (reverse("prenotazioni:dettaglio", args=["T-2026-001"]), False),
        (reverse("prenotazioni:carica_ricevuta", args=["T-2026-001"]), False),
        ("/info/regolamento/", False),
    ],
)
def test_indirizzi_dei_file(indirizzo, atteso):
    script = (settings.BASE_DIR / "static/tana/js/file-app.js").read_text(encoding="utf-8")
    trovata = re.search(r"const FILE = /(.+)/;", script)
    assert trovata
    assert bool(re.search(trovata[1].replace(r"\/", "/"), indirizzo)) is atteso
