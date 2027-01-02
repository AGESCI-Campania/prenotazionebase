"""Conservazione degli account (D-36): prove che cercano di far sbagliare la cancellazione."""

import datetime
import re
import zoneinfo

import pytest
from allauth.account.models import EmailAddress
from allauth.core import context as allauth_context
from allauth.socialaccount.helpers import complete_social_login
from allauth.socialaccount.models import SocialAccount, SocialLogin
from django.apps import apps
from django.conf import settings as impostazioni
from django.contrib.auth.models import AnonymousUser
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.backends.db import SessionStore
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.mail import EmailMessage
from django.db import connection
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone
from wagtail.users.models import UserProfile

from tana.accounts.models import Nomina, Ruolo, User
from tana.accounts.services import (
    RUOLI_SOLO_SESTANTE,
    allinea_ruoli_globali,
    nomina,
    nomina_per_email,
    revoca,
)
from tana.aggiornamenti.models import RichiestaAggiornamento
from tana.base.models import Configurazione
from tana.core.models import EventoStorico, GiornoConservazione
from tana.core.services import storico
from tana.prenotazioni import conservazione, flusso, messaggi
from tana.prenotazioni import conservazione_account as ca
from tana.prenotazioni.importazione import collega_a_utente
from tana.prenotazioni.models import (
    Contatto,
    Messaggio,
    Pagamento,
    Prenotazione,
    Stato,
)

from .test_richieste_senza_account import compila, link
from .utils import richiesta

pytestmark = pytest.mark.django_db

ROMA = zoneinfo.ZoneInfo("Europe/Rome")
UTC = datetime.UTC
MINUTO = datetime.timedelta(minutes=1)
GIORNO = datetime.timedelta(days=1)
TRENTA = datetime.timedelta(days=30)
EMAIL = "scompare@example.org"
PASSWORD = "castagno-antico-42"


def roma(anno, mese, giorno, ora=10, minuto=0) -> datetime.datetime:
    """Istante dell'ora italiana, in UTC come quello di `timezone.now()`."""
    return datetime.datetime(anno, mese, giorno, ora, minuto, tzinfo=ROMA).astimezone(UTC)


ADESSO = roma(2030, 5, 15)
ANTICO = roma(2027, 1, 10)


def imposta(utente, *, accesso=ANTICO, avviso=None, creato=ANTICO):
    User.objects.filter(pk=utente.pk).update(
        last_login=accesso, date_joined=creato, avviso_cancellazione_il=avviso
    )


def scaduto(email=EMAIL, adesso=ADESSO, **campi) -> User:
    """Account da cancellare: non usato da anni e avvisato 40 giorni prima."""
    utente = User.objects.create_user(email, **campi)
    imposta(utente, avviso=adesso - 40 * GIORNO)
    return utente


def esiste(utente) -> bool:
    return User.objects.filter(pk=utente.pk).exists()


def avviso_di(utente):
    return User.objects.get(pk=utente.pk).avviso_cancellazione_il


def in_elenco(queryset, utente) -> bool:
    return queryset.filter(pk=utente.pk).exists()


def gira(adesso) -> GiornoConservazione | None:
    return ca.conserva_account(adesso)


# --- Limiti -----------------------------------------------------------------------------


def test_limite_dell_avviso_30_giorni_prima_dei_24_mesi():
    utente = User.objects.create_user(EMAIL)
    imposta(utente, accesso=roma(2028, 5, 15, 12))
    soglia = roma(2030, 5, 15, 12) - TRENTA
    assert not in_elenco(ca.da_avvisare(soglia - MINUTO), utente)
    assert in_elenco(ca.da_avvisare(soglia + MINUTO), utente)


def test_limite_dei_24_mesi():
    utente = User.objects.create_user(EMAIL)
    ultimo = roma(2028, 5, 15, 12)
    scadenza = roma(2030, 5, 15, 12)
    imposta(utente, accesso=ultimo, avviso=scadenza - 40 * GIORNO)
    assert not in_elenco(ca.da_cancellare(scadenza - MINUTO), utente)
    assert in_elenco(ca.da_cancellare(scadenza + MINUTO), utente)


def test_limite_del_preavviso_di_30_giorni():
    utente = User.objects.create_user(EMAIL)
    avviso = roma(2030, 5, 1, 12)
    imposta(utente, avviso=avviso)
    assert not in_elenco(ca.da_cancellare(avviso + TRENTA - MINUTO), utente)
    assert in_elenco(ca.da_cancellare(avviso + TRENTA + MINUTO), utente)


def test_senza_accessi_vale_la_creazione():
    utente = User.objects.create_user(EMAIL)
    creato = roma(2028, 5, 15, 12)
    scadenza = roma(2030, 5, 15, 12)
    imposta(utente, accesso=None, creato=creato, avviso=scadenza - 40 * GIORNO)
    assert not in_elenco(ca.da_cancellare(scadenza - MINUTO), utente)
    assert in_elenco(ca.da_cancellare(scadenza + MINUTO), utente)


def test_senza_avviso_non_si_cancella_mai():
    utente = User.objects.create_user(EMAIL)
    imposta(utente)
    assert not ca.da_cancellare(roma(2040, 1, 1)).exists()
    gira(roma(2040, 1, 1))
    assert esiste(utente)


def test_limite_dei_30_giorni_senza_conferma():
    utente = User.objects.create_user(EMAIL)
    EmailAddress.objects.create(user=utente, email=EMAIL, verified=False, primary=True)
    creato = roma(2030, 3, 10, 12)
    imposta(utente, accesso=None, creato=creato)
    # 30 × 24 ore: non dipende dal cambio dell'ora (31 marzo 2030)
    assert not in_elenco(ca.mai_confermati(creato + TRENTA - MINUTO), utente)
    assert in_elenco(ca.mai_confermati(creato + TRENTA + MINUTO), utente)


def test_29_febbraio_ultimo_accesso():
    utente = User.objects.create_user(EMAIL)
    ultimo = roma(2028, 2, 29, 12)
    imposta(utente, accesso=ultimo)
    # Due anni dopo il 29 febbraio non c'è: la soglia è il 1° marzo, mai il 28 febbraio
    soglia = datetime.datetime(2030, 3, 1, tzinfo=UTC)
    assert not in_elenco(ca.da_avvisare(soglia - TRENTA - MINUTO), utente)
    assert in_elenco(ca.da_avvisare(soglia - TRENTA + MINUTO), utente)
    imposta(utente, accesso=ultimo, avviso=soglia - 40 * GIORNO)
    assert not in_elenco(ca.da_cancellare(soglia - MINUTO), utente)
    assert in_elenco(ca.da_cancellare(soglia + MINUTO), utente)


def test_29_febbraio_giorno_dell_esecuzione():
    utente = User.objects.create_user(EMAIL)
    imposta(utente, accesso=roma(2030, 2, 28, 12), avviso=roma(2032, 1, 20))
    assert not in_elenco(ca.da_cancellare(roma(2032, 2, 28, 11, 59)), utente)
    assert in_elenco(ca.da_cancellare(roma(2032, 2, 28, 12, 1)), utente)
    assert in_elenco(ca.da_cancellare(roma(2032, 2, 29, 12, 1)), utente)


def test_29_febbraio_data_annunciata(mailoutbox):
    utente = User.objects.create_user(EMAIL)
    imposta(utente, accesso=roma(2028, 2, 29, 12))
    gira(roma(2030, 1, 30, 9, 30))
    assert "dal 1 marzo 2030" in mailoutbox[0].body


@pytest.mark.parametrize(
    ("avvisato", "presto", "dopo"),
    [
        # Ora legale in primavera: 30 × 24 ore finiscono un'ora «più tardi» sull'orologio
        (roma(2030, 3, 1, 9), roma(2030, 3, 31, 9, 30), roma(2030, 3, 31, 10, 30)),
        # Ritorno all'ora solare
        (roma(2030, 10, 15, 9, 30), roma(2030, 11, 14, 8, 29), roma(2030, 11, 14, 8, 31)),
    ],
)
def test_cambio_dell_ora_legale(avvisato, presto, dopo):
    utente = User.objects.create_user(EMAIL)
    imposta(utente, avviso=avvisato)
    assert not in_elenco(ca.da_cancellare(presto), utente)
    assert in_elenco(ca.da_cancellare(dopo), utente)
    assert dopo - avvisato >= TRENTA


@pytest.mark.parametrize("mese", [1, 7])
def test_prima_delle_9_non_fa_nulla(mese):
    utente = scaduto(adesso=roma(2030, mese, 15))
    assert gira(roma(2030, mese, 15, 8, 59)) is None
    assert esiste(utente) and not GiornoConservazione.objects.exists()
    assert gira(roma(2030, mese, 15, 9, 0)) is not None
    assert not esiste(utente)


def test_una_sola_volta_al_giorno():
    gira(ADESSO)
    utente = scaduto()
    assert gira(ADESSO + datetime.timedelta(hours=3)) is None
    assert esiste(utente)
    giorno = gira(ADESSO + GIORNO)
    assert giorno is not None and giorno.cancellati == 1
    assert GiornoConservazione.objects.count() == 2


# --- Ciclo intero -----------------------------------------------------------------------


def ciclo(utente, dal: datetime.date, giorni: int, posta):
    """Un giro al giorno alle 9:30; restituisce le date dell'avviso e della cancellazione."""
    avvisato = cancellato = None
    for n in range(giorni):
        giorno = dal + n * GIORNO
        adesso = roma(giorno.year, giorno.month, giorno.day, 9, 30)
        gira(adesso)
        if avvisato is None and posta:
            avvisato = adesso
        if not esiste(utente):
            cancellato = adesso
            break
    return avvisato, cancellato


def test_ciclo_giorno_per_giorno(mailoutbox):
    utente = User.objects.create_user(EMAIL)
    imposta(utente, accesso=roma(2028, 3, 20, 18))
    avvisato, cancellato = ciclo(utente, datetime.date(2030, 2, 1), 90, mailoutbox)
    # Il 18 febbraio alle 9:30 mancano più di 30 giorni; il 19 mancano 29 giorni e qualcosa
    assert avvisato == roma(2030, 2, 19, 9, 30)
    assert cancellato == roma(2030, 3, 21, 9, 30)
    assert cancellato - avvisato >= TRENTA
    (email,) = mailoutbox
    assert email.to == [EMAIL]
    assert email.reply_to == [impostazioni.EMAIL_REPLY_TO]
    assert email.subject == "[Base Aiello] Il tuo account di Tana sta per essere cancellato"
    assert "lo cancelleremo dal 21 marzo 2030" in email.body
    assert impostazioni.BASE_URL + reverse("account_login") in email.body
    assert "ti registri di nuovo con questo indirizzo" in email.body
    assert "&#" not in email.body


def test_ciclo_con_avviso_partito_in_ritardo(mailoutbox):
    utente = User.objects.create_user(EMAIL)
    imposta(utente)  # scaduto da molto
    avvisato, cancellato = ciclo(utente, datetime.date(2030, 5, 1), 45, mailoutbox)
    assert avvisato == roma(2030, 5, 1, 9, 30)
    assert cancellato == roma(2030, 5, 31, 9, 30)
    assert len(mailoutbox) == 1 and "dal 31 maggio 2030" in mailoutbox[0].body


# --- Chi non si cancella mai ------------------------------------------------------------


def intatto_dopo_un_ciclo(utente, posta):
    """Né avviso né cancellazione, anche con un avviso vecchio già scritto."""
    imposta(utente)
    gira(ADESSO)
    assert esiste(utente) and avviso_di(utente) is None and not posta
    imposta(utente, avviso=ADESSO - 40 * GIORNO)
    gira(ADESSO + GIORNO)
    assert esiste(utente) and avviso_di(utente) is None and not posta


@pytest.mark.parametrize("ruolo", [r for r in Ruolo if r not in RUOLI_SOLO_SESTANTE])
def test_ruolo_locale_attivo(ruolo, mailoutbox):
    utente = User.objects.create_user(EMAIL)
    nomina(utente, ruolo)
    intatto_dopo_un_ciclo(utente, mailoutbox)


@pytest.mark.parametrize("gruppo", ["admin-multipiattaforma", "segreteria", "tecnici"])
def test_ruolo_da_sestante(gruppo, mailoutbox):
    utente = User.objects.create_user(EMAIL)
    allinea_ruoli_globali(utente, [gruppo])
    intatto_dopo_un_ciclo(utente, mailoutbox)


@pytest.mark.parametrize("campo", ["is_superuser", "is_staff"])
def test_superutente_e_staff(campo, mailoutbox):
    utente = User.objects.create_user(EMAIL, **{campo: True})
    intatto_dopo_un_ciclo(utente, mailoutbox)


def prenotata(utente, stato, partenza=None) -> Prenotazione:
    contatto = Contatto.objects.create(
        nome="Mario Rossi", email="mario@example.org", telefono="3331234567"
    )
    prenotazione = richiesta(utente, contatto)
    campi = {"stato": stato}
    if partenza:
        campi |= {"arrivo": partenza - 2 * GIORNO, "partenza": partenza}
    # Solo nelle prove: lo stato si cambia altrimenti dal flusso
    Prenotazione.objects.filter(pk=prenotazione.pk).update(**campi)
    return prenotazione


APERTI = [Stato.RICHIESTA, Stato.APPROVATA, Stato.CONFERMATA]
CHIUSI = [Stato.CHIUSA, Stato.RIFIUTATA, Stato.SCADUTA, Stato.ANNULLATA, Stato.NON_SVOLTA]


def test_tutti_gli_stati_sono_classificati():
    assert {*APERTI, *CHIUSI, Stato.SVOLTA} == set(Stato)


@pytest.mark.parametrize("stato", APERTI)
def test_prenotazione_aperta_anche_vecchia(stato, dati, mailoutbox):
    utente = User.objects.create_user(EMAIL)
    prenotata(utente, stato, partenza=datetime.date(2027, 3, 1))
    mailoutbox.clear()
    intatto_dopo_un_ciclo(utente, mailoutbox)


def test_svolta_recente(dati, mailoutbox):
    utente = User.objects.create_user(EMAIL)
    prenotata(utente, Stato.SVOLTA, partenza=datetime.date(2028, 5, 17))
    mailoutbox.clear()
    intatto_dopo_un_ciclo(utente, mailoutbox)


def test_limite_della_svolta_vecchia(dati):
    utente = User.objects.create_user(EMAIL)
    prenotata(utente, Stato.SVOLTA, partenza=datetime.date(2028, 5, 15))
    imposta(utente, avviso=ADESSO - 40 * GIORNO)
    assert in_elenco(ca.da_cancellare(ADESSO), utente)
    Prenotazione.objects.update(partenza=datetime.date(2028, 5, 16))
    assert not in_elenco(ca.da_cancellare(ADESSO), utente)


@pytest.mark.parametrize("stato", [*CHIUSI, Stato.SVOLTA])
def test_prenotazioni_chiuse_non_trattengono(stato, dati):
    utente = User.objects.create_user(EMAIL)
    partenza = datetime.date(2028, 1, 10) if stato == Stato.SVOLTA else None
    prenotazione = prenotata(utente, stato, partenza=partenza)
    imposta(utente, avviso=ADESSO - 40 * GIORNO)
    gira(ADESSO)
    assert not esiste(utente)
    prenotazione.refresh_from_db()
    assert prenotazione.richiedente is None and prenotazione.impronta_richiedente
    assert prenotazione.stato == stato


def test_ruoli_revocati_non_trattengono():
    utente = User.objects.create_user(EMAIL)
    nomina(utente, Ruolo.PATTUGLIA)
    revoca(utente, Ruolo.PATTUGLIA)
    allinea_ruoli_globali(utente, ["segreteria"])
    allinea_ruoli_globali(utente, [])
    # Un ruolo nuovo annulla gli avvisi: questo è partito dopo la fine dei ruoli
    imposta(utente, avviso=ADESSO - 40 * GIORNO)
    gira(ADESSO)
    assert not esiste(utente) and not Nomina.objects.exists()


# --- Rientri dopo l'avviso --------------------------------------------------------------


def test_accesso_dopo_l_avviso(client, mailoutbox):
    utente = User.objects.create_user(EMAIL)
    imposta(utente)
    gira(ADESSO)
    assert avviso_di(utente) == ADESSO
    imposta(utente, accesso=ADESSO + 5 * GIORNO, avviso=ADESSO)
    gira(ADESSO + 40 * GIORNO)
    assert esiste(utente) and avviso_di(utente) is None and len(mailoutbox) == 1
    # Due anni dopo serve un avviso nuovo, con i suoi 30 giorni
    fra_tre_anni = roma(2033, 7, 1)
    gira(fra_tre_anni)
    assert esiste(utente) and len(mailoutbox) == 2 and avviso_di(utente) == fra_tre_anni


def test_ruolo_dato_e_poi_revocato_richiede_un_avviso_nuovo(mailoutbox):
    utente = User.objects.create_user(EMAIL)
    imposta(utente)
    gira(ADESSO)
    nomina(utente, Ruolo.PATTUGLIA)
    gira(ADESSO + GIORNO)  # lo scheduler vede il ruolo
    assert avviso_di(utente) is None
    revoca(utente, Ruolo.PATTUGLIA)
    gira(ADESSO + 60 * GIORNO)
    assert esiste(utente) and len(mailoutbox) == 2


def test_ruolo_dato_e_revocato_fra_due_giri(mailoutbox):
    utente = User.objects.create_user(EMAIL)
    imposta(utente)
    gira(ADESSO)
    nomina(utente, Ruolo.PATTUGLIA)
    revoca(utente, Ruolo.PATTUGLIA)
    gira(ADESSO + 40 * GIORNO)
    assert esiste(utente) and len(mailoutbox) == 2


def test_ruolo_avuto_durante_la_demo(mailoutbox):
    utente = User.objects.create_user(EMAIL)
    imposta(utente)
    gira(ADESSO)
    Configurazione.objects.filter(pk=1).update(modalita_demo=True)
    nomina(utente, Ruolo.PATTUGLIA)
    gira(ADESSO + 100 * GIORNO)
    revoca(utente, Ruolo.PATTUGLIA)
    Configurazione.objects.filter(pk=1).update(modalita_demo=False)
    gira(ADESSO + 200 * GIORNO)
    assert esiste(utente) and len(mailoutbox) == 2


# --- Guasti -----------------------------------------------------------------------------


def test_invio_fallito(monkeypatch, mailoutbox):
    primo = User.objects.create_user(EMAIL)
    secondo = User.objects.create_user("altro@example.org")
    imposta(primo)
    imposta(secondo)
    invia = EmailMessage.send

    def guasto(messaggio, *args, **kwargs):
        if EMAIL in messaggio.to:
            raise OSError("SMTP non raggiungibile")
        return invia(messaggio, *args, **kwargs)

    monkeypatch.setattr(EmailMessage, "send", guasto)
    giorno = gira(ADESSO)
    assert (giorno.avvisati, giorno.errori) == (1, 1)
    assert avviso_di(primo) is None and avviso_di(secondo) == ADESSO
    gira(ADESSO + 40 * GIORNO)
    assert esiste(primo) and not esiste(secondo) and avviso_di(primo) is None
    monkeypatch.setattr(EmailMessage, "send", invia)
    giorno = gira(ADESSO + 41 * GIORNO)
    assert giorno.avvisati == 1 and esiste(primo)
    gira(ADESSO + 70 * GIORNO)
    assert esiste(primo)
    gira(ADESSO + 72 * GIORNO)
    assert not esiste(primo)


def test_in_demo_niente_avvisi_ne_cancellazioni(mailoutbox):
    utente = scaduto()
    da_avvisare = User.objects.create_user("altro@example.org")
    imposta(da_avvisare)
    Configurazione.corrente()
    Configurazione.objects.filter(pk=1).update(modalita_demo=True)
    assert gira(ADESSO) is None
    assert esiste(utente) and avviso_di(da_avvisare) is None and not mailoutbox
    assert not GiornoConservazione.objects.exists()


def test_errore_su_un_account_non_ferma_gli_altri(monkeypatch):
    primo, secondo = scaduto(), scaduto("altro@example.org")
    terzo = User.objects.create_user("terzo@example.org")
    imposta(terzo)
    messaggio_di_prova = RichiestaAggiornamento.objects.create(
        versione="v1.0.0", richiesta_da_email=EMAIL
    )
    cancella = User.delete

    def guasto(utente, *args, **kwargs):
        if utente.email == EMAIL:
            raise RuntimeError("guasto")
        return cancella(utente, *args, **kwargs)

    monkeypatch.setattr(User, "delete", guasto)
    giorno = gira(ADESSO)
    assert (giorno.cancellati, giorno.errori, giorno.avvisati) == (1, 1, 1)
    assert esiste(primo) and not esiste(secondo)
    # La cancellazione fallita è annullata per intero
    messaggio_di_prova.refresh_from_db()
    assert messaggio_di_prova.richiesta_da_email == EMAIL


@pytest.mark.parametrize("novita", ["ruolo", "accesso", "prenotazione"])
def test_condizione_cambiata_fra_elenco_e_cancellazione(novita, dati, monkeypatch):
    utente = scaduto()
    elimina = ca._elimina

    def nel_frattempo(pk, candidati):
        if novita == "ruolo":
            nomina(utente, Ruolo.PATTUGLIA)
        elif novita == "accesso":
            User.objects.filter(pk=pk).update(last_login=ADESSO)
        else:
            prenotata(utente, Stato.RICHIESTA)
        return elimina(pk, candidati)

    monkeypatch.setattr(ca, "_elimina", nel_frattempo)
    giorno = gira(ADESSO)
    assert esiste(utente) and (giorno.cancellati, giorno.errori) == (0, 0)


def test_email_confermata_fra_elenco_e_cancellazione(monkeypatch):
    utente = User.objects.create_user(EMAIL)
    EmailAddress.objects.create(user=utente, email=EMAIL, verified=False, primary=True)
    imposta(utente, accesso=None)
    elimina = ca._elimina

    def nel_frattempo(pk, candidati):
        EmailAddress.objects.filter(user_id=pk).update(verified=True)
        return elimina(pk, candidati)

    monkeypatch.setattr(ca, "_elimina", nel_frattempo)
    giorno = gira(ADESSO)
    assert esiste(utente) and giorno.non_confermati == 0


# --- Dopo la cancellazione --------------------------------------------------------------


def righe_con(testo: str) -> dict[str, int]:
    """Tabelle del database in cui compare `testo`, in qualunque colonna."""
    trovate = {}
    with connection.cursor() as cursore:
        for tabella in connection.introspection.table_names(cursore):
            cursore.execute(
                f"SELECT count(*) FROM {connection.ops.quote_name(tabella)} AS r "
                "WHERE r::text ILIKE %s",
                [f"%{testo}%"],
            )
            if quante := cursore.fetchone()[0]:
                trovate[tabella] = quante
    return trovate


@pytest.fixture
def storia(dati, admin, pattuglia, email):
    """Un richiedente con prenotazione chiusa, pagamento, messaggi, storico, immagine."""

    def crea(nome="", cognome="", contatto_email="mario@example.org"):
        utente = User.objects.create_user(EMAIL, first_name=nome, last_name=cognome)
        EmailAddress.objects.create(user=utente, email=EMAIL, verified=True, primary=True)
        contatto = Contatto.objects.create(
            nome="Mario Rossi", email=contatto_email, telefono="3331234567"
        )
        p = email(richiesta, utente, contatto)
        email(flusso.approva, p, utente=admin)
        p.refresh_from_db()
        ricevuta = SimpleUploadedFile("bonifico.pdf", b"%PDF-1.4 prova", "application/pdf")
        pagamento = email(flusso.carica_ricevuta, p, utente=utente, ricevuta=ricevuta)
        email(flusso.verifica_ricevuta, pagamento, utente=pattuglia)
        conversazione = messaggi.con_gestione(p)
        email(messaggi.invia, conversazione, utente=utente, testo="A che ora?", da=p)
        email(messaggi.invia, conversazione, utente=pattuglia, testo="Alle 10.", da=None)
        Prenotazione.objects.filter(pk=p.pk).update(stato=Stato.CHIUSA)
        RichiestaAggiornamento.objects.create(
            versione="v1.0.0", richiesta_da=utente, richiesta_da_email=EMAIL.upper()
        )
        profilo = UserProfile.get_for_user(utente)
        profilo.avatar.save("foto.png", ContentFile(b"immagine"), save=True)
        imposta(utente, avviso=ADESSO - 40 * GIORNO)
        email.inviate.clear()
        p.refresh_from_db()
        return utente, p

    return crea


def conta():
    return {
        modello.__name__: modello.objects.count()
        for modello in (Prenotazione, Pagamento, Contatto, Messaggio, EventoStorico)
    }


@pytest.mark.parametrize(
    ("nome", "cognome", "atteso"),
    [("Giulia", "Bianchi", "Giulia Bianchi"), ("", "", "account cancellato")],
)
def test_dopo_la_cancellazione(
    nome, cognome, atteso, storia, admin, client, django_capture_on_commit_callbacks
):
    utente, prenotazione = storia(nome, cognome)
    profilo = UserProfile.get_for_user(utente)
    immagine, archivio = profilo.avatar.name, profilo.avatar.storage
    assert archivio.exists(immagine)
    prima = conta()
    suoi_eventi = list(EventoStorico.objects.filter(utente=utente).values_list("pk", flat=True))
    assert suoi_eventi and Messaggio.objects.filter(mittente=utente).count() == 1

    with django_capture_on_commit_callbacks(execute=True):
        giorno = gira(ADESSO)
    connection.check_constraints()

    assert (giorno.cancellati, giorno.errori) == (1, 0) and not esiste(utente)
    assert conta() == prima
    assert not archivio.exists(immagine)
    assert set(
        EventoStorico.objects.filter(pk__in=suoi_eventi).values_list("utente_nome", "utente")
    ) == {(atteso, None)}
    messaggio = Messaggio.objects.get(testo="A che ora?")
    assert (messaggio.mittente, messaggio.mittente_nome) == (None, atteso)
    assert RichiestaAggiornamento.objects.get().richiesta_da_email == atteso
    prenotazione.refresh_from_db()
    assert prenotazione.richiedente is None
    assert re.fullmatch(r"[0-9a-f]{64}", prenotazione.impronta_richiedente)
    assert prenotazione.pagamenti.get().ricevuta
    assert righe_con(EMAIL) == {}

    client.force_login(admin)
    risposta = client.get(reverse("gestione:scheda", args=[prenotazione.numero]))
    assert risposta.status_code == 200
    assert atteso in risposta.content.decode()
    assert EMAIL not in risposta.content.decode()


def test_il_contatto_della_prenotazione_conserva_l_email(storia):
    utente, _ = storia(contatto_email=EMAIL)
    gira(ADESSO)
    assert not esiste(utente)
    assert set(righe_con(EMAIL)) == {"prenotazioni_contatto"}


def test_scheda_non_attribuisce_alla_gestione(storia, admin, client):
    _, prenotazione = storia("Giulia", "Bianchi")
    gira(ADESSO)
    client.force_login(admin)
    pagina = client.get(reverse("gestione:scheda", args=[prenotazione.numero])).content.decode()
    assert "per conto della gestione" not in pagina


def test_anonimizzazione_dopo_la_cancellazione(storia):
    _, prenotazione = storia("Giulia", "Bianchi")
    gira(ADESSO)
    assert storico(prenotazione).filter(utente_nome="Giulia Bianchi").exists()
    Prenotazione.objects.filter(pk=prenotazione.pk).update(
        arrivo=datetime.date(2010, 7, 1), partenza=datetime.date(2010, 7, 5)
    )
    assert conservazione.anonimizza_scadute() == 1
    prenotazione.refresh_from_db()
    assert (prenotazione.impronta_richiedente, prenotazione.richiedente) == ("", None)
    assert not storico(prenotazione).exclude(utente_nome="").exists()
    assert not storico(prenotazione).exclude(utente=None).exists()
    # Resta solo nel registro degli aggiornamenti dal web, che non è di una prenotazione
    assert set(righe_con("Giulia Bianchi")) == {"aggiornamenti_richiestaaggiornamento"}
    assert righe_con(EMAIL) == {}
    # Chi torna non ritrova una prenotazione anonimizzata
    assert ca.ricollega(User.objects.create_user(EMAIL), EMAIL) == 0


# --- Ritorno ----------------------------------------------------------------------------


@pytest.fixture
def cancellato(storia):
    _, prenotazione = storia()
    gira(ADESSO)
    assert not User.objects.filter(email__iexact=EMAIL).exists()
    return prenotazione


def registra(client, indirizzo, posta, cattura) -> str:
    """Registrazione dalla pagina di allauth; restituisce il percorso del link di conferma."""
    posta.clear()
    cache.clear()  # il limite di allauth sulle email di conferma resta fra una prova e l'altra
    campi = {
        "email": indirizzo,
        "password1": PASSWORD,
        "password2": PASSWORD,
        "maggiorenne": "on",
    }
    with cattura(execute=True):
        risposta = client.post(reverse("account_signup"), campi)
    assert risposta.status_code == 302
    trovato = re.search(r"https?://[^/\s]+(/accounts/confirm-email/\S+/)", posta[-1].body)
    assert trovato, posta[-1].body
    return trovato[1]


def richiedente_di(prenotazione):
    prenotazione.refresh_from_db()
    return prenotazione.richiedente


@pytest.mark.parametrize("indirizzo", [EMAIL, "Scompare@Example.ORG"])
def test_ritorno_con_la_registrazione(
    indirizzo, cancellato, client, mailoutbox, django_capture_on_commit_callbacks
):
    percorso = registra(client, indirizzo, mailoutbox, django_capture_on_commit_callbacks)
    # Email non ancora verificata: nulla
    assert richiedente_di(cancellato) is None
    assert client.post(percorso).status_code == 302
    utente = User.objects.get(email__iexact=EMAIL)
    assert EmailAddress.objects.get(user=utente).verified
    assert richiedente_di(cancellato) == utente
    assert cancellato.impronta_richiedente == ""


def test_ritorno_con_un_altra_email(
    cancellato, client, mailoutbox, django_capture_on_commit_callbacks
):
    percorso = registra(
        client, "diversa@example.org", mailoutbox, django_capture_on_commit_callbacks
    )
    client.post(percorso)
    client.post(reverse("account_login"), {"login": "diversa@example.org", "password": PASSWORD})
    assert "_auth_user_id" in client.session
    assert richiedente_di(cancellato) is None and cancellato.impronta_richiedente


def test_accesso_senza_email_verificata_non_ricollega(cancellato):
    utente = User.objects.create_user(EMAIL)
    EmailAddress.objects.create(user=utente, email=EMAIL, verified=False, primary=True)
    from tana.prenotazioni.signals import accesso

    accesso(None, utente)
    assert richiedente_di(cancellato) is None


def test_ritorno_con_sestante(cancellato, settings):
    settings.SOCIALACCOUNT_PROVIDERS = {
        "openid_connect": {
            "APPS": [
                {
                    "provider_id": "sestante",
                    "name": "SSO AGESCI Campania",
                    "client_id": "id",
                    "secret": "segreto",
                    "settings": {"server_url": "https://auth.example.org/application/o/tana"},
                }
            ]
        }
    }
    request = RequestFactory().get("/accounts/oidc/sestante/login/callback/")
    request.session = SessionStore()
    request.user = AnonymousUser()
    request._messages = FallbackStorage(request)
    indirizzo = "SCOMPARE@example.org"
    login_sociale = SocialLogin(
        user=User(email=indirizzo),
        account=SocialAccount(
            provider="sestante",
            uid="sub-1",
            extra_data={"userinfo": {"email": indirizzo, "groups": []}, "id_token": {}},
        ),
        email_addresses=[EmailAddress(email=indirizzo, verified=False, primary=True)],
    )
    with allauth_context.request_context(request):
        assert complete_social_login(request, login_sociale).status_code == 302
    utente = User.objects.get(email__iexact=EMAIL)
    assert richiedente_di(cancellato) == utente


def test_ritorno_con_una_richiesta_senza_account(
    cancellato, client, mailoutbox, django_capture_on_commit_callbacks
):
    mailoutbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        compila(client, email=EMAIL)
    percorso = "/" + link(mailoutbox[0]).split("://", 1)[1].split("/", 1)[1]
    with django_capture_on_commit_callbacks(execute=True):
        client.post(percorso)
    utente = User.objects.get(email=EMAIL)
    assert EmailAddress.objects.get(user=utente).verified
    assert int(client.session["_auth_user_id"]) == utente.pk  # è entrato
    assert richiedente_di(cancellato) == utente


# --- Registrazioni mai confermate -------------------------------------------------------


def test_mai_confermata(client, dati, mailoutbox, django_capture_on_commit_callbacks):
    percorso = registra(client, EMAIL, mailoutbox, django_capture_on_commit_callbacks)
    utente = User.objects.get(email=EMAIL)
    assert utente.last_login is None
    mailoutbox.clear()
    ora = timezone.localtime()
    oggi = roma(ora.year, ora.month, ora.day, 23, 59)
    gira(oggi + 28 * GIORNO)
    assert esiste(utente)
    giorno = gira(oggi + 30 * GIORNO)
    assert not esiste(utente) and (giorno.non_confermati, giorno.cancellati) == (1, 0)
    assert not mailoutbox  # senza avviso
    assert righe_con(EMAIL) == {}
    assert "Conferma" in client.get(percorso).content.decode()  # il link non dà errore


def non_confermato(utente) -> User:
    EmailAddress.objects.create(user=utente, email=utente.email, verified=False, primary=True)
    imposta(utente, accesso=None)
    return utente


@pytest.mark.parametrize(
    "caso", ["ruolo", "ruolo_revocato", "prenotazione", "sestante", "entrato", "pre_registrato"]
)
def test_non_confermati_da_non_toccare(caso, dati):
    if caso == "pre_registrato":
        utente = nomina_per_email(EMAIL, Ruolo.PATTUGLIA)[0].utente
        imposta(utente, accesso=None)
    else:
        utente = non_confermato(User.objects.create_user(EMAIL))
    if caso in ("ruolo", "ruolo_revocato"):
        nomina(utente, Ruolo.PATTUGLIA)
    if caso == "ruolo_revocato":
        revoca(utente, Ruolo.PATTUGLIA)
    if caso == "prenotazione":
        prenotata(utente, Stato.ANNULLATA)
    if caso == "sestante":
        SocialAccount.objects.create(user=utente, provider="sestante", uid="x")
    if caso == "entrato":
        imposta(utente, accesso=ANTICO)
    assert not in_elenco(ca.mai_confermati(ADESSO), utente)
    giorno = gira(ADESSO)
    assert esiste(utente) and giorno.non_confermati == 0


def test_mai_confermato_cancellabile():
    utente = non_confermato(User.objects.create_user(EMAIL))
    assert gira(ADESSO).non_confermati == 1
    assert not esiste(utente)


# --- Relazioni verso User ---------------------------------------------------------------

# Ogni relazione verso l'account, con quello che succede alla riga quando si cancella. Una voce
# nuova va decisa qui e, se serve, gestita in `conservazione_account._elimina`.
RELAZIONI = {
    "account.EmailAddress.user": "CASCADE",
    "accounts.InvitoSestante.inviato_da": "SET_NULL",
    "accounts.InvitoSestante.utente": "CASCADE",
    "accounts.Nomina.assegnata_da": "SET_NULL",
    "accounts.Nomina.utente": "CASCADE",
    "accounts.User_groups.user": "CASCADE",
    "accounts.User_user_permissions.user": "CASCADE",
    "admin.LogEntry.user": "CASCADE",
    "aggiornamenti.RichiestaAggiornamento.richiesta_da": "SET_NULL",
    "core.EventoStorico.utente": "SET_NULL",
    "mfa.Authenticator.user": "CASCADE",
    "prenotazioni.BloccoTecnico.creato_da": "SET_NULL",
    "prenotazioni.Messaggio.mittente": "PROTECT",
    "prenotazioni.Pagamento.registrato_da": "SET_NULL",
    "prenotazioni.Pagamento.verificato_da": "SET_NULL",
    "prenotazioni.Prenotazione.richiedente": "PROTECT",
    "prenotazioni.RichiestaConsenso.risposto_da": "SET_NULL",
    "prenotazioni.RigaImporto.registrata_da": "SET_NULL",
    "socialaccount.SocialAccount.user": "CASCADE",
    "wagtailadmin.EditingSession.user": "CASCADE",
    "wagtailadmin.FormState.user": "CASCADE",
    "wagtailcore.APIToken.user": "CASCADE",
    "wagtailcore.Comment.resolved_by": "SET_NULL",
    "wagtailcore.Comment.user": "CASCADE",
    "wagtailcore.CommentReply.user": "CASCADE",
    "wagtailcore.ModelLogEntry.user": "DO_NOTHING",
    "wagtailcore.Page.locked_by": "SET_NULL",
    "wagtailcore.Page.owner": "SET_NULL",
    "wagtailcore.PageLogEntry.user": "DO_NOTHING",
    "wagtailcore.PageSubscription.user": "CASCADE",
    "wagtailcore.Revision.user": "SET_NULL",
    "wagtailcore.TaskState.finished_by": "SET_NULL",
    "wagtailcore.UploadedFile.uploaded_by_user": "SET_NULL",
    "wagtailcore.WorkflowState.requested_by": "SET_NULL",
    "wagtaildocs.Document.uploaded_by_user": "SET_NULL",
    "wagtailimages.Image.uploaded_by_user": "SET_NULL",
    "wagtailusers.UserProfile.user": "CASCADE",
}


def test_ogni_relazione_verso_user_e_prevista():
    trovate = {}
    for modello in apps.get_models(include_auto_created=True):
        for campo in modello._meta.local_fields:
            if campo.is_relation and campo.related_model is User:
                chiave = f"{modello._meta.label}.{campo.name}"
                trovate[chiave] = campo.remote_field.on_delete.__name__
        # Una relazione molti a molti nuova compare anche come tabella intermedia qui sopra
    assert trovate == RELAZIONI
    assert {f.name for f in User._meta.local_many_to_many} == {"groups", "user_permissions"}


def test_importata_torna_all_account_e_non_al_referente(cancellato):
    """Importata con un referente diverso dall'account cancellato: non passa al referente."""
    contatto = Prenotazione.objects.get(pk=cancellato.pk).contatto
    type(contatto).objects.filter(pk=contatto.pk).update(email="referente@example.org")
    Prenotazione.objects.filter(pk=cancellato.pk).update(id_supersaas="acc-1")
    referente = User.objects.create_user("referente@example.org")
    assert collega_a_utente(referente, referente.email) == 0
    ritorno = User.objects.create_user(EMAIL)
    assert collega_a_utente(ritorno, EMAIL) == 0
    assert ca.ricollega(ritorno, EMAIL) == 1
    assert richiedente_di(cancellato) == ritorno
