import datetime
import re

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import formats, timezone

from tana.accounts.models import Ruolo, User
from tana.base.models import Configurazione
from tana.core.models import GiornoConservazione
from tana.prenotazioni import conservazione_account
from tana.prenotazioni.tests.utils import utente_con

pytestmark = pytest.mark.django_db

URL = reverse("gestione:conservazione")


@pytest.fixture(autouse=True)
def _dati(dati):
    pass


def cliente_di(utente):
    c = Client()
    c.force_login(utente)
    return c


def contenuto(utente):
    """Solo il contenuto della pagina: intestazione e menu mostrano chi è collegato."""
    risposta = cliente_di(utente).get(URL)
    assert risposta.status_code == 200
    html = risposta.content.decode()
    return html[html.index("<h1>Conservazione dei dati</h1>") :]


def in_scadenza(email, avvisato_da):
    adesso = timezone.now()
    utente = User.objects.create_user(email, first_name="Nome", last_name="Riservato")
    User.objects.filter(pk=utente.pk).update(
        last_login=adesso - datetime.timedelta(days=800),
        avviso_cancellazione_il=adesso - datetime.timedelta(days=avvisato_da),
    )
    return User.objects.get(pk=utente.pk)


def data_estesa(momento):
    return formats.date_format(timezone.localtime(momento), "j F Y").lower()


@pytest.mark.parametrize(
    ("ruolo", "atteso"),
    [
        (Ruolo.AMMINISTRATORE, 200),
        (Ruolo.RESPONSABILE, 200),
        (Ruolo.PATTUGLIA, 403),
        (Ruolo.SEGRETERIA, 403),
        (Ruolo.REDAZIONE, 403),
        (None, 403),
    ],
)
def test_permessi(ruolo, atteso):
    utente = (
        utente_con(ruolo, "ruolo@example.org")
        if ruolo
        else User.objects.create_user("gruppo@example.org")
    )
    assert cliente_di(utente).get(URL).status_code == atteso


def test_senza_accesso(client):
    assert client.get(URL).status_code == 302


def test_voce_di_menu(admin, pattuglia):
    pagina = cliente_di(admin).get(URL).content.decode()
    assert f'active" href="{URL}"' in pagina
    assert 'name="tana-menu" open>\n        <summary class="tana-sidebar__sezione">Conf' in pagina
    assert URL not in cliente_di(pattuglia).get(reverse("gestione:cruscotto")).content.decode()


def test_elenco_vuoto(admin):
    pagina = contenuto(admin)
    assert "24 mesi" in pagina and "30 giorni prima" in pagina and "dopo 30 giorni" in pagina
    assert "Account in scadenza: <b>0</b>" in pagina
    assert "Il primo si potrà cancellare" not in pagina
    assert "Ultima esecuzione: mai." in pagina
    assert "nessun avviso né cancellazione" in pagina
    assert "<table" not in pagina and "errori" not in pagina
    assert "conservazione è ferma" not in pagina


def test_account_in_scadenza_senza_nomi(admin):
    # Il primo è avvisato da 20 giorni (cancellabile fra 10), il secondo più avanti
    primo = in_scadenza("primo@example.org", avvisato_da=20)
    in_scadenza("secondo@example.org", avvisato_da=5)
    pagina = contenuto(admin)
    assert "Account in scadenza: <b>2</b>" in pagina
    atteso = primo.avviso_cancellazione_il + conservazione_account.PREAVVISO
    assert f"cancellare dal <b>{data_estesa(atteso)}</b>" in pagina
    assert "@example.org" not in pagina and "Riservato" not in pagina


def test_la_data_e_quella_dell_email(admin, mailoutbox):
    adesso = timezone.now()
    utente = User.objects.create_user("fermo@example.org")
    # Mancano circa 20 giorni ai due anni: vale il preavviso di 30
    User.objects.filter(pk=utente.pk).update(last_login=adesso - datetime.timedelta(days=710))
    conservazione_account._avvisa(
        conservazione_account.da_avvisare(adesso).get(pk=utente.pk), adesso
    )
    data = data_estesa(conservazione_account.prima_cancellazione(adesso))
    assert data == data_estesa(adesso + conservazione_account.PREAVVISO)
    assert re.search(rf"dal {data}\.", mailoutbox[0].body)
    assert f"dal <b>{data}</b>" in contenuto(admin)


def test_giorni_ed_errori(admin):
    GiornoConservazione.objects.create(
        giorno=datetime.date(2026, 3, 1), avvisati=3, cancellati=2, non_confermati=1
    )
    # Un giorno senza niente non compare in tabella, ma è l'ultima esecuzione
    GiornoConservazione.objects.create(giorno=datetime.date(2026, 3, 2))
    pagina = contenuto(admin)
    assert (
        '<td>01/03/2026</td><td class="text-end">3</td><td class="text-end">2</td>'
        '<td class="text-end">1</td><td class="text-end">0</td>' in pagina
    )
    assert "02/03/2026" not in pagina
    assert "Ultima esecuzione: 2 marzo 2026." in pagina
    assert "registro del server" not in pagina
    GiornoConservazione.objects.create(giorno=datetime.date(2026, 3, 3), errori=1)
    pagina = contenuto(admin)
    assert "registro del server" in pagina and "03/03/2026" in pagina


def test_al_massimo_novanta_giorni(admin):
    inizio = datetime.date(2026, 1, 1)
    GiornoConservazione.objects.bulk_create(
        GiornoConservazione(giorno=inizio + datetime.timedelta(days=n), avvisati=1)
        for n in range(91)
    )
    pagina = contenuto(admin)
    assert "02/01/2026" in pagina and "01/01/2026" not in pagina


def test_demo(admin):
    Configurazione.objects.filter(pk=1).update(modalita_demo=True)
    assert "In modalità demo la conservazione è ferma" in contenuto(admin)
