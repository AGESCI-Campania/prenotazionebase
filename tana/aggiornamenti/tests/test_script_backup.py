"""Prove di scripts/backup.sh con docker finto: cosa si cancella e quando."""

import os
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

import pytest

RADICE_PROGETTO = Path(__file__).resolve().parents[3]
GIORNO = 24 * 60 * 60
# Un'ora di margine sopra e sotto il limite esatto
ORA = 1 / 24

# Unici programmi veri raggiungibili dallo script: il docker vero resta fuori
PROGRAMMI = [
    "bash",
    "cat",
    "chmod",
    "cp",
    "cut",
    "date",
    "dirname",
    "du",
    "find",
    "gzip",
    "head",
    "mkdir",
    "mktemp",
    "mv",
    "rm",
    "sed",
    "tail",
    "tar",
]

DOCKER_FINTO = """#!/bin/sh
case "$*" in
*pg_dump*) [ -e dump-fallisce ] && exit 1; echo "-- dump" ;;
*" web tar "*) echo dati ;;
esac
exit 0
"""


class Server:
    def __init__(self, tmp: Path) -> None:
        self.radice = tmp / "server"
        bin_finti = tmp / "bin"
        bin_finti.mkdir()
        (self.radice / "scripts").mkdir(parents=True)
        for nome in ("backup.sh", "_comune.sh"):
            shutil.copy(RADICE_PROGETTO / "scripts" / nome, self.radice / "scripts" / nome)
        for nome in PROGRAMMI:
            vero = shutil.which(nome)
            assert vero, f"programma mancante: {nome}"
            (bin_finti / nome).symlink_to(vero)
        (bin_finti / "docker").write_text(DOCKER_FINTO)
        (bin_finti / "docker").chmod(0o755)
        (self.radice / "pyproject.toml").write_text('version = "1.0.0"\n')
        (self.radice / ".env").write_text("")
        self.ambiente = {"PATH": str(bin_finti), "HOME": str(tmp), "TMPDIR": str(tmp)}

    def file(self, percorso: str, giorni: float) -> str:
        """Crea un file modificato `giorni` fa."""
        completo = self.radice / percorso
        completo.parent.mkdir(parents=True, exist_ok=True)
        completo.write_text("x")
        istante = time.time() - giorni * GIORNO
        os.utime(completo, (istante, istante))
        return percorso

    def esiste(self, percorso: str) -> bool:
        return (self.radice / percorso).exists()

    def backup(self) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", str(self.radice / "scripts" / "backup.sh")],
            env=self.ambiente,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def archivi_nuovi(self) -> list[Path]:
        anno = time.strftime("%Y")
        return list((self.radice / "backups").glob(f"prenotazionebase-{anno}*.tar.gz"))


@pytest.fixture
def server(tmp_path: Path) -> Server:
    return Server(tmp_path)


def _vecchi_e_recenti(server: Server) -> tuple[list[str], list[str]]:
    vecchi, recenti = [], []
    # I nomi con «2000» non si confondono con l'archivio nuovo, che inizia con l'anno in corso
    for modello, giorni in (
        ("backups/prenotazionebase-2000-{}.tar.gz", 14),
        ("backups/tana-db-{}.sql.gz", 30),
        ("aggiornamenti/log/aggiornamento-{}.log", 180),
    ):
        vecchi.append(server.file(modello.format("vecchio"), giorni + ORA))
        recenti.append(server.file(modello.format("recente"), giorni - ORA))
    vecchi.append(server.file("backups/tana-2000.tar.gz", 14 + ORA))
    return vecchi, recenti


def test_cancella_solo_le_copie_scadute(server):
    vecchi, recenti = _vecchi_e_recenti(server)
    estranei = [
        server.file("backups/note.txt", 400),
        server.file("aggiornamenti/log/altro.log", 400),
        server.file("aggiornamenti/stato.json", 400),
    ]
    esito = server.backup()
    assert esito.returncode == 0, esito.stdout + esito.stderr
    assert [p for p in vecchi if server.esiste(p)] == []
    assert [p for p in recenti + estranei if not server.esiste(p)] == []
    (nuovo,) = server.archivi_nuovi()
    with tarfile.open(nuovo) as archivio:
        assert set(archivio.getnames()) >= {"database.sql", "env", "versione"}


def test_se_il_backup_fallisce_non_cancella(server):
    vecchi, recenti = _vecchi_e_recenti(server)
    (server.radice / "dump-fallisce").touch()
    assert server.backup().returncode != 0
    assert [p for p in vecchi + recenti if not server.esiste(p)] == []


@pytest.mark.parametrize("valore", ["0", "00"])
def test_zero_giorni_tiene_solo_l_archivio_nuovo(server, valore):
    (server.radice / ".env").write_text(f"BACKUP_GIORNI={valore}\n")
    precedente = server.file("backups/prenotazionebase-2000.tar.gz", ORA)
    esito = server.backup()
    assert esito.returncode == 0, esito.stdout + esito.stderr
    assert not server.esiste(precedente)
    assert len(server.archivi_nuovi()) == 1


def test_giorni_con_zero_iniziale(server):
    # «08» non deve essere letto come numero ottale
    (server.radice / ".env").write_text("BACKUP_GIORNI=08\n")
    vecchio = server.file("backups/prenotazionebase-2000-vecchio.tar.gz", 8 + ORA)
    recente = server.file("backups/prenotazionebase-2000-recente.tar.gz", 8 - ORA)
    esito = server.backup()
    assert esito.returncode == 0, esito.stdout + esito.stderr
    assert not server.esiste(vecchio)
    assert server.esiste(recente)
