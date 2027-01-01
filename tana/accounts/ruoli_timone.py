"""Ruoli comunicati a Timone, in sola lettura (D-35, contratto INTEGRAZIONE-RUOLI.md v1).

Timone chiede di alcune persone (identificativo di Sestante ed email) se hanno un account e quali
ruoli hanno adesso. Mai superutenti né persone che Tana non riconosce come adulte; nei log solo
quante persone, mai chi.
"""

import hmac
import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount
from django.conf import settings
from django.db.models import Exists, OuterRef, Prefetch, Q
from django.db.models.functions import Lower
from django.utils import timezone

from .models import Nomina, User
from .services import solo_adulti

log = logging.getLogger("tana.ruoli_timone")

VERSIONE = 1
PIATTAFORMA = "tana"  # slug su Sestante
PROVIDER = "sestante"
MASSIMO = 100
LUNGHEZZA_MINIMA_TOKEN = 32
LUNGHEZZA_MASSIMA = 254


class RichiestaErrata(Exception):
    """Corpo non conforme al contratto (422). Il testo non contiene mai dati ricevuti."""


@dataclass(frozen=True)
class Persona:
    uid: str
    email: str


def attivo() -> bool:
    """Spento senza token, o con un token troppo corto (c'è un avviso di `manage.py check`)."""
    return len(settings.TIMONE_RUOLI_TOKEN) >= LUNGHEZZA_MINIMA_TOKEN


def autorizzato(intestazione: str) -> bool:
    schema, _, token = intestazione.partition(" ")
    return schema.lower() == "bearer" and hmac.compare_digest(
        token.strip().encode(), settings.TIMONE_RUOLI_TOKEN.encode()
    )


def _testo(valore: Any) -> str:
    if not isinstance(valore, str) or not valore.strip() or len(valore) > LUNGHEZZA_MASSIMA:
        raise RichiestaErrata("uid ed email sono obbligatori e devono essere testi.")
    try:
        valore.encode()
    except UnicodeEncodeError:  # surrogati isolati
        raise RichiestaErrata("uid ed email contengono caratteri non validi.") from None
    if "\x00" in valore:  # PostgreSQL lo rifiuta
        raise RichiestaErrata("uid ed email contengono caratteri non validi.")
    return valore


def leggi(corpo: Any) -> list[Persona]:
    persone = corpo.get("persone") if isinstance(corpo, dict) else None
    if not isinstance(persone, list) or not 1 <= len(persone) <= MASSIMO:
        raise RichiestaErrata(f"Serve l'elenco «persone», da 1 a {MASSIMO}.")
    if not all(isinstance(p, dict) for p in persone):
        raise RichiestaErrata("Ogni persona deve avere uid ed email.")
    # L'uid torna a Timone così com'è arrivato
    lette = [Persona(_testo(p.get("uid")), _testo(p.get("email")).strip()) for p in persone]
    if len({p.uid for p in lette}) != len(lette):
        raise RichiestaErrata("Gli uid non si possono ripetere.")
    return lette


def _ruolo(nomina: Nomina) -> dict[str, Any]:
    return {
        "codice": nomina.ruolo,
        "etichetta": nomina.get_ruolo_display(),
        "origine": "sestante" if nomina.da_sso else "locale",
        "ambito": None,
        # Dei ruoli globali Tana sa solo quando li ha visti al login, non da quando valgono
        "dal": None
        if nomina.da_sso
        else timezone.localtime(nomina.assegnata_il).date().isoformat(),
        "al": None,
    }


def _voce(persona: Persona, esito: str) -> dict[str, Any]:
    return {
        "uid": persona.uid,
        "esito": esito,
        "riconosciuta_per": None,
        "attiva": None,
        "ruoli": [],
    }


def _trovata(persona: Persona, utente: Any, riconosciuta_per: str) -> dict[str, Any]:
    return _voce(persona, "trovata") | {
        "riconosciuta_per": riconosciuta_per,
        "attiva": utente.is_active,
        "ruoli": [_ruolo(n) for n in utente.nomine_valide] if utente.is_active else [],
    }


def comunica(persone: list[Persona]) -> dict[str, Any]:
    """La risposta del contratto, con un numero di query che non dipende da quante persone sono."""
    per_uid = dict(
        SocialAccount.objects.filter(
            provider=PROVIDER, uid__in=[p.uid for p in persone]
        ).values_list("uid", "user_id")
    )
    utenti = (
        User.objects.annotate(email_minuscola=Lower("email"))
        .filter(
            Q(pk__in=list(per_uid.values()))
            | Q(email_minuscola__in={p.email.lower() for p in persone})
        )
        .annotate(
            con_sestante=Exists(
                SocialAccount.objects.filter(provider=PROVIDER, user=OuterRef("pk"))
            ),
            con_nomine=Exists(Nomina.objects.filter(utente=OuterRef("pk"))),
            # Registrazione mai confermata: l'email può essere di un'altra persona
            email_da_verificare=Exists(
                EmailAddress.objects.filter(
                    user=OuterRef("pk"), email__iexact=OuterRef("email"), verified=False
                )
            ),
        )
        .prefetch_related(
            Prefetch(
                "nomine",
                queryset=Nomina.objects.valide().order_by("ruolo", "da_sso"),
                to_attr="nomine_valide",
            )
        )
    )
    per_pk: dict[int, Any] = {}
    per_email: dict[str, list[Any]] = defaultdict(list)
    for utente in utenti:
        per_pk[utente.pk] = utente
        per_email[utente.email.lower()].append(utente)
    adulti = set(solo_adulti(User.objects.filter(pk__in=per_pk)).values_list("pk", flat=True))

    def escluso(utente: Any) -> bool:
        return utente.is_superuser or utente.is_staff or utente.pk not in adulti

    def voce(persona: Persona) -> dict[str, Any]:
        if (pk := per_uid.get(persona.uid)) is not None:
            utente = per_pk[pk]
            if escluso(utente):
                return _voce(persona, "non_trovata")
            return _trovata(persona, utente, "uid")
        trovati = per_email.get(persona.email.lower(), [])
        # Le esclusioni vengono prima di «ambigua» (contratto § 4)
        if not trovati or any(
            escluso(u) or (u.email_da_verificare and not u.con_nomine) for u in trovati
        ):
            return _voce(persona, "non_trovata")
        if len(trovati) > 1 or trovati[0].con_sestante:
            return _voce(persona, "ambigua")
        return _trovata(persona, trovati[0], "email")

    voci = [voce(p) for p in persone]
    log.info(
        "Ruoli per Timone: %d persone chieste, %d trovate",
        len(voci),
        sum(v["esito"] == "trovata" for v in voci),
    )
    return {
        "versione": VERSIONE,
        "piattaforma": PIATTAFORMA,
        "generato_il": timezone.localtime().isoformat(timespec="seconds"),
        "persone": voci,
    }
