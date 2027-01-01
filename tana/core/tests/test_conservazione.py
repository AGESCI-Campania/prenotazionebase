"""Scadenza dei registri (D-36)."""

import logging
import logging.handlers
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from axes.models import AccessAttempt, AccessAttemptExpiration, AccessFailureLog, AccessLog
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.utils import timezone

from tana.core import conservazione
from tana.core.log import configurazione
from tana.core.management.commands.scheduler import SCADENZE


def _istante(anno: int, mese: int, giorno: int, ora: int = 12, minuto: int = 0) -> datetime:
    return timezone.make_aware(datetime(anno, mese, giorno, ora, minuto))


ADESSO = _istante(2027, 3, 10)


def _scrivi(percorso: Path, testo: str, modifica: datetime = ADESSO) -> Path:
    percorso.write_text(testo)
    os.utime(percorso, (modifica.timestamp(), modifica.timestamp()))
    return percorso


def _nomi(cartella: Path) -> set[str]:
    return {p.name for p in cartella.iterdir()}


def test_niente_rotazione_se_manca_vuoto_o_di_oggi(tmp_path):
    assert conservazione.ruota_registro(tmp_path, ADESSO) is None
    registro = _scrivi(tmp_path / "tana.log", "", ADESSO - timedelta(days=3))
    assert conservazione.ruota_registro(tmp_path, ADESSO) is None
    _scrivi(registro, "2027-03-10 08:00:00,000 INFO x: ciao\n")
    assert conservazione.ruota_registro(tmp_path, ADESSO) is None
    assert _nomi(tmp_path) == {"tana.log"}


def test_rotazione_del_giorno_finito(tmp_path):
    # Righe anche dopo mezzanotte: il nome è quello del giorno finito
    _scrivi(
        tmp_path / "tana.log",
        "2027-03-09 08:00:00,000 INFO x: a\n2027-03-10 00:01:00,000 INFO x: b\n",
        _istante(2027, 3, 10, 0, 1),
    )
    nuovo = conservazione.ruota_registro(tmp_path, _istante(2027, 3, 10, 0, 4))
    assert nuovo == tmp_path / "tana-2027-03-09.log"
    assert _nomi(tmp_path) == {"tana-2027-03-09.log"}
    # Seconda esecuzione: niente da fare
    assert conservazione.ruota_registro(tmp_path, _istante(2027, 3, 10, 0, 9)) is None


def test_rotazione_con_data_dell_ultima_scrittura(tmp_path):
    _scrivi(tmp_path / "tana.log", "2027-03-01 08:00:00,000 INFO x: a\n", _istante(2027, 3, 5))
    assert conservazione.ruota_registro(tmp_path, ADESSO) == tmp_path / "tana-2027-03-05.log"


@pytest.mark.parametrize(
    ("testo", "scritto", "atteso"),
    [
        # La prima riga è la coda di un traceback: vale la prima data che si trova
        ('  File "x.py"\n2027-03-09 08:00:00,000 INFO x: a\n', 9, "tana-2027-03-09.log"),
        # Nessuna data: vale l'ultima scrittura
        ("senza data\n", 8, "tana-2027-03-08.log"),
        ("2027-99-99 data impossibile\n", 8, "tana-2027-03-08.log"),
    ],
)
def test_rotazione_senza_data_nella_prima_riga(tmp_path, testo, scritto, atteso):
    _scrivi(tmp_path / "tana.log", testo, _istante(2027, 3, scritto))
    assert conservazione.ruota_registro(tmp_path, ADESSO) == tmp_path / atteso


def test_rotazione_per_dimensione_senza_sovrascrivere(tmp_path):
    riga = "2027-03-10 08:00:00,000 INFO x: a\n"
    _scrivi(tmp_path / "tana-2027-03-10.log", "primo")
    _scrivi(tmp_path / "tana-2027-03-10-1.log", "secondo")
    limite = conservazione.DIMENSIONE_MASSIMA
    registro = _scrivi(tmp_path / "tana.log", riga.ljust(limite, "x"))
    assert conservazione.ruota_registro(tmp_path, ADESSO) is None  # 5 MB esatti: non li supera
    _scrivi(registro, riga.ljust(limite + 1, "x"))
    assert conservazione.ruota_registro(tmp_path, ADESSO) == tmp_path / "tana-2027-03-10-2.log"
    assert (tmp_path / "tana-2027-03-10.log").read_text() == "primo"
    assert (tmp_path / "tana-2027-03-10-1.log").read_text() == "secondo"
    assert not registro.exists()


def test_rotazione_non_segue_i_link(tmp_path):
    altro = _scrivi(tmp_path / "altro", "dati\n", ADESSO - timedelta(days=5))
    (tmp_path / "tana.log").symlink_to(altro)
    assert conservazione.ruota_registro(tmp_path, ADESSO) is None
    assert _nomi(tmp_path) == {"altro", "tana.log"}


def test_cancella_i_registri_scaduti(tmp_path):
    scaduto = ADESSO - timedelta(days=180)
    recente = ADESSO - timedelta(days=179)
    for nome in ("tana-2026-09-11.log", "tana.log.1", "tana.log.12"):
        _scrivi(tmp_path / nome, "x", scaduto)
    _scrivi(tmp_path / "tana-2026-09-12.log", "x", recente)
    _scrivi(tmp_path / "tana.log.2", "x", recente)
    assert conservazione.cancella_registri_vecchi(tmp_path, ADESSO) == 3
    assert _nomi(tmp_path) == {"tana-2026-09-12.log", "tana.log.2"}
    assert conservazione.cancella_registri_vecchi(tmp_path, ADESSO) == 0


def test_file_estranei_cartelle_e_link_intatti(tmp_path):
    cartella = tmp_path / "logs"
    cartella.mkdir()
    vecchio = ADESSO - timedelta(days=400)
    estranei = {"tana.log", "altro.log", "tana.log.bak", "tana-note.txt", "gunicorn.log.1"}
    for nome in estranei:
        _scrivi(cartella / nome, "x", vecchio)
    (cartella / "tana-cartella.log").mkdir()
    os.utime(cartella / "tana-cartella.log", (vecchio.timestamp(),) * 2)
    fuori = _scrivi(tmp_path / "fuori.log", "x", vecchio)
    link = cartella / "tana-2020-01-01.log"
    link.symlink_to(fuori)
    os.utime(link, (vecchio.timestamp(),) * 2, follow_symlinks=False)
    assert conservazione.cancella_registri_vecchi(cartella, ADESSO) == 0
    assert _nomi(cartella) == estranei | {"tana-cartella.log", "tana-2020-01-01.log"}
    assert fuori.exists()


def test_numero_massimo_di_file_ruotati(tmp_path):
    for n in range(conservazione.FILE_RUOTATI_MASSIMI + 2):
        _scrivi(tmp_path / f"tana-{n:04}.log", "x", ADESSO - timedelta(minutes=n))
    assert conservazione.cancella_registri_vecchi(tmp_path, ADESSO) == 2
    assert len(_nomi(tmp_path)) == conservazione.FILE_RUOTATI_MASSIMI
    assert "tana-0000.log" in _nomi(tmp_path)
    assert "tana-0401.log" not in _nomi(tmp_path)


def test_due_processi_durante_la_rotazione(tmp_path):
    percorso = tmp_path / "tana.log"
    gestori = [logging.handlers.WatchedFileHandler(percorso) for _ in range(2)]

    def scrivi(testo: str) -> None:
        for n, gestore in enumerate(gestori):
            gestore.handle(logging.makeLogRecord({"msg": f"{testo}-{n}"}))

    try:
        scrivi("prima")
        ieri = _istante(2027, 3, 9).timestamp()
        os.utime(percorso, (ieri, ieri))
        nuovo = conservazione.ruota_registro(tmp_path, ADESSO)
        assert nuovo is not None
        scrivi("dopo")
    finally:
        for gestore in gestori:
            gestore.close()
    assert nuovo.read_text().split() == ["prima-0", "prima-1"]
    assert percorso.read_text().split() == ["dopo-0", "dopo-1"]


def test_il_logging_di_produzione_riapre_il_file(tmp_path):
    gestore = configurazione(tmp_path)["handlers"]["file"]
    assert gestore["class"] == "logging.handlers.WatchedFileHandler"


@pytest.mark.django_db
def test_cancella_accessi_vecchi():
    for modello in (AccessLog, AccessAttempt, AccessFailureLog):
        for giorni in (179, 180):
            extra = {"failures_since_start": 1} if modello is AccessAttempt else {}
            riga = modello.objects.create(
                username=f"{giorni}@example.org", user_agent=str(giorni), **extra
            )
            # attempt_time è auto_now_add: si cambia dopo la creazione
            modello.objects.filter(pk=riga.pk).update(attempt_time=ADESSO - timedelta(days=giorni))
    # La riga collegata, cancellata a cascata, non si conta
    AccessAttemptExpiration.objects.create(
        access_attempt=AccessAttempt.objects.get(username="180@example.org"), expires_at=ADESSO
    )
    assert conservazione.cancella_accessi_vecchi(ADESSO) == 3
    for modello in (AccessLog, AccessAttempt, AccessFailureLog):
        assert list(modello.objects.values_list("username", flat=True)) == ["179@example.org"]
    assert conservazione.cancella_accessi_vecchi(ADESSO) == 0


def _sessione() -> str:
    sessione = SessionStore()
    sessione["x"] = 1
    sessione.create()
    return str(sessione.session_key)


@pytest.mark.django_db
def test_cancella_sessioni_scadute():
    valida, scaduta = _sessione(), _sessione()
    Session.objects.filter(pk=scaduta).update(expire_date=timezone.now() - timedelta(seconds=1))
    conservazione.cancella_sessioni_scadute()
    assert list(Session.objects.values_list("pk", flat=True)) == [valida]


@pytest.mark.django_db
def test_pulisci_registri(settings, tmp_path):
    settings.LOG_DIR = tmp_path
    _scrivi(tmp_path / "tana.log", "2020-01-01 08:00:00,000 INFO x: a\n", _istante(2020, 1, 1))
    conservazione.pulisci_registri()
    assert _nomi(tmp_path) == set()  # ruotato e subito cancellato perché scaduto
    assert conservazione.pulisci_registri in SCADENZE


def test_un_errore_non_ferma_gli_altri_passi(settings, monkeypatch, caplog, tmp_path):
    settings.LOG_DIR = tmp_path / "manca"  # la cancellazione dei file va in errore
    eseguiti = []

    def guasto() -> None:
        raise RuntimeError("guasto")

    monkeypatch.setattr(conservazione, "cancella_accessi_vecchi", guasto)
    monkeypatch.setattr(conservazione, "cancella_sessioni_scadute", lambda: eseguiti.append(1))
    conservazione.pulisci_registri()
    assert eseguiti == [1]
    assert "registri vecchi" in caplog.text
    assert "accessi" in caplog.text


def test_senza_log_dir(settings, monkeypatch):
    assert not hasattr(settings, "LOG_DIR")  # c'è solo nelle impostazioni di produzione
    for nome in ("ruota_registro", "cancella_registri_vecchi"):
        monkeypatch.setattr(conservazione, nome, lambda *a: pytest.fail("non va chiamata"))
    for nome in ("cancella_accessi_vecchi", "cancella_sessioni_scadute"):
        monkeypatch.setattr(conservazione, nome, lambda: None)
    conservazione.pulisci_registri()
