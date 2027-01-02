"""Permessi di Tana (§6): unica fonte di verità per viste, servizi, PDF ed export."""

import copy
from typing import Any

from .models import Ruolo
from .services import RUOLI_SOLO_SESTANTE, ruoli_attivi

# Il responsabile della base ha gli stessi permessi dell'amministratore (§6)
AMMINISTRAZIONE = frozenset({Ruolo.AMMINISTRATORE, Ruolo.RESPONSABILE})
# "Tutto il ruolo Pattuglia (e quindi anche amministratore e responsabile)" (D-26)
PATTUGLIA = AMMINISTRAZIONE | {Ruolo.PATTUGLIA}

PERMESSO_NOTIFICHE = "prenotazioni.ricevi_notifiche_gestione"
# Ruoli che responsabile e amministratore assegnano (e per cui invitano su Sestante) senza la
# segreteria (P-12): mai Amministratore o Responsabile
RUOLI_DELEGATI = frozenset({Ruolo.PATTUGLIA, Ruolo.REDAZIONE})


def _ha(utente: Any, ruoli: frozenset[str]) -> bool:
    if not getattr(utente, "is_authenticated", False) or not utente.is_active:
        return False
    return utente.is_superuser or bool(ruoli_attivi(utente) & ruoli)


def con_ruoli_sestante(utente: Any) -> Any:
    """L'utente come sarà dopo essere ripassato da Sestante (D-38): per menu e pagina iniziale, mai
    per autorizzare qualcosa."""
    if not getattr(utente, "is_authenticated", False):
        return utente
    copia = copy.copy(utente)
    copia.ruoli_sestante_in_sessione = True
    return copia


def e_amministrazione(utente: Any) -> bool:
    """Approvare e rifiutare, decisioni discrezionali, blocchi tecnici, listini, configurazione."""
    return _ha(utente, AMMINISTRAZIONE)


def e_pattuglia(utente: Any) -> bool:
    """Verificare acconti, registrare pagamenti, consuntivi, messaggi, arrivi e partenze."""
    return _ha(utente, PATTUGLIA)


def vede_tutte_le_prenotazioni(utente: Any) -> bool:
    """La segreteria vede tutto in sola lettura."""
    return _ha(utente, PATTUGLIA | {Ruolo.SEGRETERIA})


def vede_aggiornamenti(utente: Any) -> bool:
    """Pagina Aggiornamenti (P-20): amministrazione e ruolo tecnico di Sestante (D-37)."""
    return _ha(utente, AMMINISTRAZIONE | {Ruolo.TECNICO})


def solo_tecnico(utente: Any) -> bool:
    """Ha soltanto il ruolo tecnico (D-37): appena entra arriva agli Aggiornamenti."""
    return not utente.is_superuser and ruoli_attivi(utente) == {Ruolo.TECNICO}


def pagina_gestione(utente: Any) -> str | None:
    """Prima pagina della gestione per l'utente (nome dell'URL): con il ruolo tecnico e
    senza vedere le prenotazioni, gli Aggiornamenti."""
    if vede_tutte_le_prenotazioni(utente):
        return "gestione:cruscotto"
    return "gestione:aggiornamenti" if vede_aggiornamenti(utente) else None


def ruoli_assegnabili(utente: Any) -> frozenset[str]:
    """Ruoli locali che l'utente può assegnare e revocare (P-12): la segreteria tutti quelli locali,
    responsabile e amministratore solo Pattuglia e Redazione."""
    if _ha(utente, frozenset({Ruolo.SEGRETERIA})):
        return frozenset(Ruolo.values) - RUOLI_SOLO_SESTANTE
    if e_amministrazione(utente):
        return RUOLI_DELEGATI
    return frozenset()


def assegna_ruoli(utente: Any) -> bool:
    return bool(ruoli_assegnabili(utente))


def solo_sso(utente: Any) -> bool:
    """Chi ha un ruolo di gestione entra solo con Sestante, mai con la password (P-13).

    Contano anche i ruoli sospesi (D-38): la sospensione toglie permessi, mai protezioni.
    Unica eccezione il superutente tecnico di emergenza, che ha la MFA TOTP obbligatoria.
    """
    return not utente.is_superuser and utente.nomine.filter(attiva=True).exists()


def e_titolare(utente: Any, prenotazione: Any) -> bool:
    return (
        getattr(utente, "is_authenticated", False)
        and prenotazione.richiedente_id is not None
        and prenotazione.richiedente_id == utente.pk
    )


def vede_info_interne(utente: Any) -> bool:
    """Info interne del sito (D-18, D-20): gruppi con una prenotazione confermata e gestione."""
    if vede_tutte_le_prenotazioni(utente) or _ha(utente, frozenset({Ruolo.REDAZIONE})):
        return True
    if not getattr(utente, "is_authenticated", False) or not utente.is_active:
        return False
    from tana.prenotazioni.models import Prenotazione, Stato

    return Prenotazione.objects.filter(richiedente=utente, stato=Stato.CONFERMATA).exists()
