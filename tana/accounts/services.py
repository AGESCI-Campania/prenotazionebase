"""Ruoli di gestione: nomine e gruppi Django collegati (§6, P-12, D-28)."""

import logging
from typing import Any

from allauth.account.models import EmailAddress
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.utils import timezone

from .models import MaggioreEta, Nomina, Ruolo, User

log = logging.getLogger("tana.accounts")

# Claim `groups` di Sestante → ruolo globale di Tana (D-28); gli altri gruppi si ignorano
RUOLI_DA_SESTANTE = {
    "admin-multipiattaforma": Ruolo.AMMINISTRATORE,
    "segreteria": Ruolo.SEGRETERIA,
    "tecnici": Ruolo.TECNICO,
}
# Ruoli che nessuno assegna da Tana, neanche la segreteria (D-37)
RUOLI_SOLO_SESTANTE = frozenset({Ruolo.TECNICO})


def gruppo(ruolo: str) -> Group:
    """Gruppo Django del ruolo (stesso nome dell'etichetta)."""
    gruppo, _ = Group.objects.get_or_create(name=Ruolo(ruolo).label)
    return gruppo


def gruppi_spenti(ruoli: set[str]) -> list[str]:
    """Nomi dei gruppi dei ruoli che l'utente non ha fra quelli indicati."""
    return [r.label for r in Ruolo if r not in ruoli]


def ruoli_validi(utente: User) -> set[str]:
    """Ruoli dell'utente a prescindere dalla sessione: email, gruppi, Timone."""
    if not utente.is_authenticated:
        return set()
    return set(utente.nomine.valide().values_list("ruolo", flat=True))


def ruoli_attivi(utente: User) -> set[str]:
    """Ruoli che danno permessi adesso: nella sessione di chi ha letto i gruppi da troppo tempo
    i ruoli globali non contano (D-38, `sessione.py`)."""
    if not utente.is_authenticated:
        return set()
    nomine = utente.nomine.valide()
    if not utente.ruoli_sestante_in_sessione:
        nomine = nomine.filter(da_sso=False)
    return set(nomine.values_list("ruolo", flat=True))


def solo_adulti(utenti: QuerySet[User]) -> QuerySet[User]:
    """Chi Tana riconosce come adulto (D-34): ha o ha avuto un ruolo di gestione, oppure risulta
    maggiorenne. Tana non conosce l'età di nessuno: gli altri non si sa."""
    nomine = Nomina.objects.filter(utente=OuterRef("pk"))  # anche revocate
    return utenti.filter(Q(Exists(nomine)) | ~Q(maggiore_eta=""))


def e_adulto(utente: User) -> bool:
    return solo_adulti(User.objects.filter(pk=utente.pk)).exists()


def dichiara_maggiore_eta(utente: User) -> None:
    """La persona ha spuntato la casella; la prima dichiarazione resta con la sua data."""
    if utente.maggiore_eta == MaggioreEta.DICHIARATA:
        return
    utente.maggiore_eta = MaggioreEta.DICHIARATA
    utente.maggiore_eta_il = timezone.now()
    utente.save(update_fields=["maggiore_eta", "maggiore_eta_il"])


def allinea_gruppi(utente: User) -> None:
    """L'utente è nei gruppi dei ruoli con almeno una nomina attiva, e solo in quelli.

    Nell'admin Django entra solo il superutente tecnico (`is_staff`): strutture e categorie si
    modificano nell'editor del sito e nella gestione.
    """
    attivi = ruoli_validi(utente)
    for ruolo in Ruolo:
        if ruolo in attivi:
            utente.groups.add(gruppo(ruolo))
        else:
            utente.groups.remove(gruppo(ruolo))
    staff = utente.is_superuser
    if utente.is_staff != staff:
        utente.is_staff = staff
        utente.save(update_fields=["is_staff"])


def _non_a_se_stessi(assegnata_da: Any, email: str) -> None:
    """Un ruolo lo assegna sempre un'altra persona (D-39): chi ha un ruolo da Sestante non deve
    poterselo tenere con uno locale. Unica eccezione il superutente di emergenza."""
    if assegnata_da is None or assegnata_da.is_superuser:
        return
    if (
        assegnata_da.email.lower() == email.lower()
        or EmailAddress.objects.filter(user=assegnata_da, email__iexact=email).exists()
    ):
        raise ValidationError(
            "Non puoi assegnare un ruolo a te stesso: chiedilo a un'altra persona che può farlo."
        )


@transaction.atomic
def nomina(utente: User, ruolo: str, *, assegnata_da: Any = None) -> Nomina:
    """Assegna un ruolo locale (lo fa la segreteria, P-12). Idempotente anche con due richieste
    contemporanee (doppio clic): le nomine dello stesso utente si mettono in fila."""
    if ruolo in RUOLI_SOLO_SESTANTE:
        raise ValueError("Questo ruolo arriva solo da Sestante.")
    _non_a_se_stessi(assegnata_da, utente.email)
    User.objects.select_for_update().filter(pk=utente.pk).first()
    esistente = utente.nomine.filter(ruolo=ruolo, da_sso=False, attiva=True).first()
    risultato = esistente or Nomina.objects.create(
        utente=utente, ruolo=ruolo, assegnata_da=assegnata_da
    )
    allinea_gruppi(utente)
    return risultato


@transaction.atomic
def nomina_per_email(email: str, ruolo: str, *, assegnata_da: Any = None) -> tuple[Nomina, bool]:
    """Assegna un ruolo locale per email; se l'account non esiste lo pre-registra (P-12).

    L'account nasce senza password (P-13): al primo login Sestante il collegamento per email
    (D-28) lo aggancia, con i ruoli già assegnati. Restituisce la nomina e se l'account è nuovo.
    """
    _non_a_se_stessi(assegnata_da, email)
    utente = User.objects.filter(email__iexact=email).first()
    creato = utente is None
    if utente is None:
        try:
            with transaction.atomic():
                utente = User.objects.create_user(email)
        except IntegrityError:
            # Creato nel frattempo da una richiesta contemporanea (doppio clic)
            utente = User.objects.get(email__iexact=email)
            creato = False
    return nomina(utente, ruolo, assegnata_da=assegnata_da), creato


@transaction.atomic
def revoca(utente: User, ruolo: str) -> None:
    """Revoca un ruolo locale; le nomine da Sestante le gestisce solo il login SSO."""
    utente.nomine.filter(ruolo=ruolo, da_sso=False, attiva=True).update(attiva=False)
    allinea_gruppi(utente)


@transaction.atomic
def allinea_ruoli_globali(utente: User, groups: list[str]) -> None:
    """Ruoli globali dal claim `groups` di Sestante, ricalcolati a ogni login SSO (D-28).

    Crea le nomine `da_sso` mancanti, conferma le altre (D-38) e revoca quelle non più nel claim;
    le nomine locali non si toccano mai.
    """
    # In fila con lo scheduler, che potrebbe sospendere i ruoli in questo momento
    User.objects.select_for_update().filter(pk=utente.pk).first()
    attesi = {RUOLI_DA_SESTANTE[g] for g in groups if g in RUOLI_DA_SESTANTE}
    nomine_sso = utente.nomine.filter(da_sso=True, attiva=True)
    nomine_sso.exclude(ruolo__in=attesi).update(attiva=False)
    nomine_sso.update(confermata_il=timezone.now())
    presenti = set(nomine_sso.values_list("ruolo", flat=True))
    for ruolo in attesi - presenti:
        Nomina.objects.create(utente=utente, ruolo=ruolo, da_sso=True)
    allinea_gruppi(utente)


def sospendi_ruoli_globali() -> int:
    """Scadenza dello scheduler: chi ha un ruolo globale sospeso (D-38) esce dal gruppo del ruolo,
    quindi dalle email di gestione e dall'editor. Rientra al primo accesso con Sestante."""
    sospesi = 0
    scadute = Nomina.objects.filter(da_sso=True, attiva=True).exclude(
        pk__in=Nomina.objects.valide().values("pk")
    )
    for utente in User.objects.filter(nomine__in=scadute).distinct():
        try:
            with transaction.atomic():
                # Un accesso contemporaneo può averli appena confermati
                User.objects.select_for_update().filter(pk=utente.pk).first()
                if not utente.groups.filter(name__in=gruppi_spenti(ruoli_validi(utente))).exists():
                    continue
                allinea_gruppi(utente)
        except DatabaseError:
            log.exception("Ruoli globali non sospesi per l'utente n. %s", utente.pk)
            continue
        log.info("Ruoli globali sospesi per l'utente n. %s", utente.pk)
        sospesi += 1
    return sospesi
