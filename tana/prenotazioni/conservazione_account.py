"""Conservazione degli account (D-36): avviso e cancellazione di quelli non più usati.

Sta qui e non in `tana.accounts` perché deve conoscere le prenotazioni. La cancellazione è
definitiva: ogni condizione si ricontrolla sull'account bloccato, subito prima di cancellarlo.
"""

import datetime
import logging
from typing import Any

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount
from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q, QuerySet
from django.db.models.functions import Coalesce
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac

from tana.accounts.models import Nomina, User
from tana.aggiornamenti.models import RichiestaAggiornamento
from tana.base.models import Configurazione
from tana.core.models import EventoStorico, GiornoConservazione

from .models import Messaggio, Prenotazione, Stato

log = logging.getLogger("tana.conservazione")

ANNI_SENZA_ACCESSI = 2
PREAVVISO = datetime.timedelta(days=30)
ATTESA_CONFERMA = datetime.timedelta(days=30)
# Le email di avviso partono in orario ragionevole
DALLE_ORE = 9
SENZA_NOME = "account cancellato"
PREFISSO_OGGETTO = "[Base Aiello] "


def _anni_fa(adesso: datetime.datetime, anni: int) -> datetime.datetime:
    try:
        return adesso.replace(year=adesso.year - anni)
    except ValueError:  # 29 febbraio
        return adesso.replace(year=adesso.year - anni, day=28)


def _tra_anni(momento: datetime.datetime, anni: int) -> datetime.datetime:
    try:
        return momento.replace(year=momento.year + anni)
    except ValueError:  # 29 febbraio: un giorno in più, mai in meno
        return momento.replace(year=momento.year + anni, month=3, day=1)


def _eliminabili(adesso: datetime.datetime) -> QuerySet[Any]:
    """Account che si possono cancellare se non usati, con `ultimo_accesso` (o la creazione).

    Mai chi ha un ruolo attivo, il superutente tecnico o chi ha prenotazioni aperte. Una
    prenotazione svolta resta aperta fino al consuntivo, ma non oltre due anni: lo storico
    importato non arriva mai a «chiusa».
    """
    aperte = Prenotazione.objects.filter(richiedente=OuterRef("pk")).filter(
        Q(stato__in=(Stato.RICHIESTA, Stato.APPROVATA, Stato.CONFERMATA))
        | Q(stato=Stato.SVOLTA, partenza__gt=_anni_fa(adesso, ANNI_SENZA_ACCESSI).date())
    )
    return (
        User.objects.filter(is_superuser=False, is_staff=False)
        .exclude(Exists(Nomina.objects.valide().filter(utente=OuterRef("pk"))))
        .exclude(Exists(aperte))
        .annotate(ultimo_accesso=Coalesce("last_login", "date_joined"))
    )


def da_avvisare(adesso: datetime.datetime) -> QuerySet[Any]:
    return _eliminabili(adesso).filter(
        avviso_cancellazione_il=None,
        ultimo_accesso__lte=_anni_fa(adesso + PREAVVISO, ANNI_SENZA_ACCESSI),
    )


def avvisati(adesso: datetime.datetime) -> QuerySet[Any]:
    """In scadenza: l'avviso è partito e da allora nessun accesso."""
    return _eliminabili(adesso).filter(avviso_cancellazione_il__gt=F("ultimo_accesso"))


def da_cancellare(adesso: datetime.datetime) -> QuerySet[Any]:
    return avvisati(adesso).filter(
        ultimo_accesso__lte=_anni_fa(adesso, ANNI_SENZA_ACCESSI),
        avviso_cancellazione_il__lte=adesso - PREAVVISO,
    )


def mai_confermati(adesso: datetime.datetime) -> QuerySet[User]:
    """Registrazioni con l'email mai confermata: nessun accesso, ruolo (anche passato) o
    prenotazione. Chi è pre-registrato dalla gestione non ha un indirizzo da confermare."""
    indirizzi = EmailAddress.objects.filter(user=OuterRef("pk"))
    return User.objects.filter(
        Exists(indirizzi.filter(verified=False)),
        ~Exists(indirizzi.filter(verified=True)),
        ~Exists(SocialAccount.objects.filter(user=OuterRef("pk"))),
        ~Exists(Nomina.objects.filter(utente=OuterRef("pk"))),
        ~Exists(Prenotazione.objects.filter(richiedente=OuterRef("pk"))),
        is_superuser=False,
        is_staff=False,
        last_login=None,
        date_joined__lte=adesso - ATTESA_CONFERMA,
    )


def data_cancellazione(
    ultimo_accesso: datetime.datetime, avvisato_il: datetime.datetime
) -> datetime.datetime:
    """Da quando un account avvisato si può cancellare: la stessa data per email e gestione."""
    return max(avvisato_il + PREAVVISO, _tra_anni(ultimo_accesso, ANNI_SENZA_ACCESSI))


def prima_cancellazione(adesso: datetime.datetime) -> datetime.datetime | None:
    """La data più vicina fra gli account in scadenza; None se non ce ne sono."""
    righe = avvisati(adesso).values_list("ultimo_accesso", "avviso_cancellazione_il")
    return min((data_cancellazione(*riga) for riga in righe), default=None)


def _impronta(email: str) -> str:
    """Impronta non leggibile dell'email; serve la SECRET_KEY per confrontarla."""
    return salted_hmac(
        "tana.conservazione_account", email.strip().lower(), algorithm="sha256"
    ).hexdigest()


def ricollega(utente: Any, email: str) -> int:
    """Chi si registra di nuovo con la stessa email (verificata) ritrova le sue prenotazioni."""
    if not email:
        return 0
    return Prenotazione.objects.filter(
        richiedente=None, impronta_richiedente=_impronta(email)
    ).update(richiedente=utente, impronta_richiedente="")


def _annulla_avvisi_superati(adesso: datetime.datetime) -> None:
    """Chi è rientrato, o ora ha un ruolo o una prenotazione aperta, non è più in scadenza: un
    vecchio avviso non deve valere per una scadenza futura."""
    User.objects.exclude(avviso_cancellazione_il=None).exclude(
        pk__in=avvisati(adesso).values("pk")
    ).update(avviso_cancellazione_il=None)


def _avvisa(utente: Any, adesso: datetime.datetime) -> None:
    """L'avviso vale solo se l'email è partita: altrimenti si riprova il giorno dopo."""
    dal = data_cancellazione(utente.ultimo_accesso, adesso)
    EmailMessage(
        PREFISSO_OGGETTO + "Il tuo account di Tana sta per essere cancellato",
        render_to_string(
            "accounts/email/avviso_cancellazione.txt",
            {
                "dal": timezone.localtime(dal).date(),
                "accesso": settings.BASE_URL + reverse("account_login"),
                "base_url": settings.BASE_URL,
            },
        ),
        to=[utente.email],
        reply_to=[settings.EMAIL_REPLY_TO],
    ).send()
    User.objects.filter(pk=utente.pk).update(avviso_cancellazione_il=adesso)


def _elimina(pk: int, candidati: QuerySet[Any]) -> bool:
    """Cancella l'account se è ancora fra i `candidati`; prenotazioni, storico e messaggi restano."""
    with transaction.atomic():
        # Prima il blocco, poi il controllo: un accesso o una nomina appena fatti si vedono
        utente = User.objects.select_for_update().filter(pk=pk).first()
        if utente is None or not candidati.filter(pk=pk).exists():
            return False
        nome = utente.get_full_name()[:200] or SENZA_NOME
        Prenotazione.objects.filter(richiedente=utente).update(
            richiedente=None, impronta_richiedente=_impronta(utente.email)
        )
        Messaggio.objects.filter(mittente=utente).update(mittente=None, mittente_nome=nome)
        EventoStorico.objects.filter(utente=utente).update(utente=None, utente_nome=nome)
        RichiestaAggiornamento.objects.filter(richiesta_da_email__iexact=utente.email).update(
            richiesta_da_email=nome
        )
        profilo = getattr(utente, "wagtail_userprofile", None)
        if profilo is not None and profilo.avatar:
            immagine, archivio = profilo.avatar.name, profilo.avatar.storage
            transaction.on_commit(lambda: archivio.delete(immagine), robust=True)
        utente.delete()
    return True


def conserva_account(adesso: datetime.datetime | None = None) -> GiornoConservazione | None:
    """Scadenza dello scheduler, una volta al giorno. In modalità demo (D-32) non fa nulla: gli
    avvisi non partirebbero."""
    adesso = adesso or timezone.now()
    locale = timezone.localtime(adesso)
    if locale.hour < DALLE_ORE or Configurazione.corrente().modalita_demo:
        return None
    giorno, nuovo = GiornoConservazione.objects.get_or_create(giorno=locale.date())
    if not nuovo:
        return None
    _annulla_avvisi_superati(adesso)
    for candidati, campo in (
        (da_cancellare(adesso), "cancellati"),
        (mai_confermati(adesso), "non_confermati"),
    ):
        for pk in list(candidati.values_list("pk", flat=True)):
            try:
                fatto = _elimina(pk, candidati)
            except Exception:  # un account che non si cancella non ferma gli altri
                log.exception("Account %s non cancellato", pk)
                giorno.errori += 1
            else:
                setattr(giorno, campo, getattr(giorno, campo) + fatto)
    for utente in da_avvisare(adesso):
        try:
            _avvisa(utente, adesso)
        except Exception:
            log.exception("Avviso di cancellazione non inviato all'account %s", utente.pk)
            giorno.errori += 1
        else:
            giorno.avvisati += 1
    giorno.save()
    if giorno.cancellati or giorno.non_confermati or giorno.avvisati:
        log.info(
            "Account: %d cancellati, %d mai confermati, %d avvisati",
            giorno.cancellati,
            giorno.non_confermati,
            giorno.avvisati,
        )
    return giorno
