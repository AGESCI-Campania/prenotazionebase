"""Scadenza dei registri (D-36): rotazione di `tana.log` e cancellazione di ciò che è vecchio.

`tana.log` è scritto da più processi (worker gunicorn e scheduler): lo ruota solo lo scheduler,
rinominandolo; ogni processo lo riapre da sé (WatchedFileHandler).
"""

import logging
import os
import re
import stat
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from functools import partial
from importlib import import_module
from pathlib import Path

from axes.models import AccessAttempt, AccessFailureLog, AccessLog
from django.conf import settings
from django.utils import timezone

GIORNI_REGISTRI = 180
DIMENSIONE_MASSIMA = 5 * 1024 * 1024
FILE_RUOTATI_MASSIMI = 400

NOME_REGISTRO = "tana.log"
_RUOTATO = re.compile(r"tana-.*\.log|tana\.log\.[0-9]+")
_DATA_RIGA = re.compile(rb"^([0-9]{4}-[0-9]{2}-[0-9]{2}) ", re.MULTILINE)

log = logging.getLogger("tana.conservazione")


def _giorno(istante: float) -> date:
    return timezone.localtime(datetime.fromtimestamp(istante, UTC)).date()


def _giorno_di_inizio(registro: Path) -> date | None:
    """Data della prima riga che ne ha una (le righe di un traceback non ce l'hanno)."""
    with registro.open("rb") as f:
        trovata = _DATA_RIGA.search(f.read(64 * 1024))
    if not trovata:
        return None
    try:
        return date.fromisoformat(trovata[1].decode())
    except ValueError:
        return None


def ruota_registro(cartella: Path, adesso: datetime | None = None) -> Path | None:
    """Rinomina `tana.log` se è di un giorno passato o troppo grande; restituisce il nome nuovo."""
    registro = cartella / NOME_REGISTRO
    try:
        info = registro.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
        return None
    oggi = timezone.localtime(adesso or timezone.now()).date()
    scritto = _giorno(info.st_mtime)
    # Senza data nel file vale l'ultima scrittura
    inizio = _giorno_di_inizio(registro) or scritto
    if inizio < oggi:
        # Poche righe dopo mezzanotte non cambiano il giorno a cui il file appartiene
        giorno = max(inizio, min(scritto, oggi - timedelta(days=1)))
    elif info.st_size > DIMENSIONE_MASSIMA:
        giorno = scritto
    else:
        return None
    destinazione = cartella / f"tana-{giorno.isoformat()}.log"
    progressivo = 0
    while True:
        try:
            # A differenza di rename, link non sovrascrive un file esistente
            os.link(registro, destinazione)
            break
        except FileExistsError:
            progressivo += 1
            destinazione = cartella / f"tana-{giorno.isoformat()}-{progressivo}.log"
    registro.unlink()
    return destinazione


def cancella_registri_vecchi(cartella: Path, adesso: datetime | None = None) -> int:
    """Cancella i file ruotati scaduti o in eccesso; restituisce quanti."""
    limite = ((adesso or timezone.now()) - timedelta(days=GIORNI_REGISTRI)).timestamp()
    ruotati: list[tuple[float, str, Path]] = []
    with os.scandir(cartella) as voci:
        for voce in voci:
            if _RUOTATO.fullmatch(voce.name) and voce.is_file(follow_symlinks=False):
                modifica = voce.stat(follow_symlinks=False).st_mtime
                ruotati.append((modifica, voce.name, Path(voce.path)))
    ruotati.sort(reverse=True)  # i più recenti per primi
    cancellati = 0
    for posizione, (modifica, _, percorso) in enumerate(ruotati):
        if modifica <= limite or posizione >= FILE_RUOTATI_MASSIMI:
            percorso.unlink(missing_ok=True)
            cancellati += 1
    return cancellati


def cancella_accessi_vecchi(adesso: datetime | None = None) -> int:
    """Cancella le righe di django-axes scadute; restituisce quante."""
    limite = (adesso or timezone.now()) - timedelta(days=GIORNI_REGISTRI)
    cancellate = 0
    for modello in (AccessLog, AccessAttempt, AccessFailureLog):
        _, per_modello = modello.objects.filter(attempt_time__lte=limite).delete()
        cancellate += per_modello.get(modello._meta.label, 0)
    return cancellate


def cancella_sessioni_scadute() -> None:
    """Come il comando `clearsessions`."""
    import_module(settings.SESSION_ENGINE).SessionStore.clear_expired()


def pulisci_registri() -> None:
    """Scadenza per lo scheduler: un errore in un passo non ferma gli altri."""
    passi: list[tuple[str, Callable[[], object]]] = []
    cartella = getattr(settings, "LOG_DIR", None)  # c'è solo in produzione
    if cartella:
        passi += [
            ("rotazione", partial(ruota_registro, Path(cartella))),
            ("registri vecchi", partial(cancella_registri_vecchi, Path(cartella))),
        ]
    passi += [("accessi", cancella_accessi_vecchi), ("sessioni", cancella_sessioni_scadute)]
    for nome, passo in passi:
        try:
            passo()
        except Exception:
            log.exception("Pulizia dei registri non riuscita: %s", nome)
