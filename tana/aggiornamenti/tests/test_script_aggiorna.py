"""Prove di scripts/aggiorna.sh con docker finto, senza database, rete, sudo o systemd.

Ogni prova crea un repo «origin» con due release e un clone che fa da server.
"""

import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

RADICE_PROGETTO = Path(__file__).resolve().parents[3]
VECCHIA, NUOVA = "v1.0.0", "v1.1.0"
VECCHIE = {"tana": "tana@v1.0.0", "tana-nginx": "tana-nginx@v1.0.0"}
NUOVE = {"tana": "tana@v1.1.0", "tana-nginx": "tana-nginx@v1.1.0"}

# Unici programmi veri raggiungibili dallo script: docker, sudo e systemctl veri restano fuori
PROGRAMMI = [
    "awk",
    "bash",
    "cat",
    "chmod",
    "comm",
    "cp",
    "cut",
    "date",
    "dirname",
    "env",
    "find",
    "git",
    "grep",
    "gzip",
    "gunzip",
    "head",
    "id",
    "ln",
    "ls",
    "mkdir",
    "mktemp",
    "mv",
    "rm",
    "sed",
    "sort",
    "stat",
    "tail",
    "tar",
    "tee",
    "touch",
    "tr",
    "uname",
    "wc",
    "xargs",
]

# Le unit systemd non vanno mai toccate: funzioni vuote in coda a _tana.sh
SENZA_SYSTEMD = """
installa_servizio_systemd() { :; }
installa_backup_systemd() { :; }
installa_aggiornamenti_systemd() { :; }
"""

DOCKER_FINTO = r"""
import json, os, signal, sys, time
from pathlib import Path

signal.signal(signal.SIGTERM, signal.SIG_DFL)
BASE = Path(os.environ["FINTO"])
STATO = BASE / "docker.json"
s = json.loads(STATO.read_text())
argomenti = sys.argv[1:]
cantiere = None
if argomenti[:1] == ["compose"]:
    resto = argomenti[1:]
    while resto[:1] in (["--project-directory"], ["-f"]):
        if resto[0] == "--project-directory":
            cantiere = Path(resto[1])
        resto = resto[2:]
    argomenti = ["compose", *resto]
comando = " ".join(argomenti)

with (BASE / "chiamate.jsonl").open("a") as f:
    head = (Path(os.environ["SERVER"]) / ".git" / "HEAD").read_text().strip()
    f.write(json.dumps({"c": comando, "head": head, "tag": s["tag"],
                        "manutenzione": s["manutenzione"]}) + "\n")

def salva():
    tmp = STATO.with_suffix(".tmp")
    tmp.write_text(json.dumps(s))
    tmp.replace(STATO)

def blocca():
    # Ferma il comando finché la prova non manda il segnale
    if s["blocca"] and s["blocca"] in comando:
        salva()
        (BASE / "bloccato").touch()
        time.sleep(60)
        sys.exit(1)

def nuovo_contenitore(servizio, immagine):
    s["contatore"] += 1
    s["contenitori"][servizio] = {"id": f"c{s['contatore']}", "immagine": immagine}

if argomenti[0] == "info":
    if "--format" in argomenti:
        print("/var/lib/docker")
elif argomenti[:2] == ["network", "inspect"]:
    pass
elif argomenti[:2] == ["image", "inspect"]:
    nome = argomenti[-1]
    if nome not in s["tag"]:
        sys.exit(1)
    print(s["tag"][nome])
elif argomenti[:2] == ["image", "tag"]:
    if argomenti[2] not in s["tag"]:
        sys.exit(1)
    s["tag"][argomenti[3]] = s["tag"][argomenti[2]]
elif argomenti[:2] == ["image", "rm"]:
    if s["tag"].pop(argomenti[2], None) is None:
        sys.exit(1)
elif argomenti[:2] == ["image", "prune"]:
    pass
elif argomenti[0] == "inspect":
    for c in s["contenitori"].values():
        if c["id"] == argomenti[-1]:
            print("unhealthy" if c["immagine"].split("@")[1] in s["malate"] else "healthy")
            break
    else:
        sys.exit(1)
elif argomenti[:2] == ["compose", "version"]:
    pass
elif argomenti[:2] == ["compose", "build"]:
    servizio = argomenti[-1]
    blocca()
    if servizio == s["build_fallisce"]:
        sys.exit(17)
    immagine = {"web": "tana", "nginx": "tana-nginx"}[servizio]
    versione = ((cantiere or Path.cwd()) / "VERSIONE").read_text().strip()
    etichetta = "nuova" if cantiere else "locale"
    s["tag"][f"{immagine}:{etichetta}"] = f"{immagine}@{versione}"
elif argomenti[:2] == ["compose", "pull"]:
    pass
elif argomenti[:2] == ["compose", "exec"]:
    resto = argomenti[3:]
    if resto[0] == "db":
        if "pg_dump" in comando:
            print("-- inizio del dump", flush=True)
            blocca()
            if s["dump_fallisce"]:
                sys.exit(1)
            if s["sparisce"]:
                s["tag"].pop(s["sparisce"], None)
            print("-- fine del dump")
        else:
            print("\n".join(s["migrazioni"]))
    elif "dati_iniziali" in resto:
        print("Dati iniziali a posto")
    else:
        azione = resto[resto.index("manutenzione") + 1]
        if azione == "stato":
            print("attiva" if s["manutenzione"] else "disattiva")
        else:
            s["manutenzione"] = azione == "attiva"
elif argomenti[:2] == ["compose", "ps"]:
    if "-q" in argomenti and argomenti[-1] in s["contenitori"]:
        print(s["contenitori"][argomenti[-1]]["id"])
elif argomenti[:2] == ["compose", "up"]:
    blocca()
    forza = "--force-recreate" in argomenti
    solo_nginx = "--no-deps" in argomenti
    for servizio in ("nginx",) if solo_nginx else ("web", "scheduler", "nginx"):
        immagine = s["tag"]["tana-nginx:locale" if servizio == "nginx" else "tana:locale"]
        attuale = s["contenitori"].get(servizio)
        if attuale and not forza:
            if attuale["immagine"] == immagine or s["non_ricrea"] in ("senza_forza", "mai"):
                continue
        if attuale and forza and s["non_ricrea"] == "mai":
            continue
        nuovo_contenitore(servizio, immagine)
        if servizio == "web" and immagine.endswith(s["migra"] or "-"):
            s["migrazioni"].append("prenotazioni|0099_nuova")
elif argomenti[:2] == ["compose", "stop"]:
    for servizio in argomenti[2:]:
        s["contenitori"].pop(servizio, None)
elif argomenti[:2] == ["compose", "logs"]:
    pass
else:
    print(f"docker finto: comando non previsto: {comando}", file=sys.stderr)
    (BASE / "imprevisti").open("a").write(comando + "\n")
    sys.exit(99)
salva()
"""


def _eseguibile(percorso: Path, testo: str) -> None:
    percorso.write_text(testo)
    percorso.chmod(0o755)


class Server:
    """Server finto: clone installato alla v1.0.0, docker finto e PATH isolato."""

    def __init__(self, tmp: Path) -> None:
        self.finto = tmp / "finto"
        self.origin = tmp / "origin"
        self.radice = tmp / "server"
        self.temporanei = tmp / "tmp"
        bin_finti = tmp / "bin"
        for cartella in (self.finto, self.origin, self.temporanei, bin_finti):
            cartella.mkdir()

        for nome in PROGRAMMI:
            vero = shutil.which(nome)
            assert vero, f"programma mancante: {nome}"
            (bin_finti / nome).symlink_to(vero)
        python = os.path.realpath(sys.executable)
        (bin_finti / "python3").symlink_to(python)
        _eseguibile(bin_finti / "docker", f"#!{python} -IS\n{DOCKER_FINTO}")
        _eseguibile(bin_finti / "sleep", "#!/bin/sh\nexit 0\n")
        _eseguibile(
            bin_finti / "df",
            '#!/bin/sh\nfile="$FINTO/df-disco"; [ "$2" = . ] || file="$FINTO/df-immagini"\n'
            'printf "Filesystem MB Used Available\\nfinto 1 1 %s\\n" "$(cat "$file")"\n',
        )
        for vietato in ("sudo", "systemctl"):
            _eseguibile(
                bin_finti / vietato,
                f'#!/bin/sh\necho "{vietato} $*" >> "$FINTO/vietati"\nexit 1\n',
            )
        (self.finto / "df-disco").write_text("100000")
        (self.finto / "df-immagini").write_text("100000")

        configurazione = tmp / "gitconfig"
        configurazione.write_text("[init]\n\tdefaultBranch = main\n")
        self.ambiente = {
            "PATH": str(bin_finti),
            "HOME": str(tmp),
            "TMPDIR": str(self.temporanei),
            "LANG": "C.UTF-8",
            "FINTO": str(self.finto),
            "SERVER": str(self.radice),
            "GIT_CONFIG_GLOBAL": str(configurazione),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Prova",
            "GIT_AUTHOR_EMAIL": "prova@example.invalid",
            "GIT_COMMITTER_NAME": "Prova",
            "GIT_COMMITTER_EMAIL": "prova@example.invalid",
        }
        self._crea_repo()

        contenitori = {
            servizio: {"id": f"c{n}", "immagine": VECCHIE[immagine]}
            for n, (servizio, immagine) in enumerate(
                (("web", "tana"), ("scheduler", "tana"), ("nginx", "tana-nginx")), start=1
            )
        }
        contenitori["db"] = {"id": "c4", "immagine": "postgres@18"}
        self.scrivi_stato(
            {
                "tag": {f"{nome}:locale": identita for nome, identita in VECCHIE.items()},
                "contenitori": contenitori,
                "contatore": 4,
                "manutenzione": False,
                "migrazioni": ["prenotazioni|0001_initial"],
                "blocca": "",
                "build_fallisce": "",
                "dump_fallisce": False,
                "sparisce": "",
                "malate": [],
                "migra": "",
                "non_ricrea": "",
            }
        )

    def git(self, cartella: Path, *argomenti: str) -> str:
        return subprocess.run(
            ["git", "-C", str(cartella), *argomenti],
            env=self.ambiente,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def _crea_repo(self) -> None:
        script = self.origin / "scripts"
        script.mkdir()
        for nome in ("aggiorna.sh", "_comune.sh", "_tana.sh"):
            shutil.copy(RADICE_PROGETTO / "scripts" / nome, script / nome)
        with (script / "_tana.sh").open("a") as f:
            f.write(SENZA_SYSTEMD)
        (self.origin / ".gitignore").write_text("/backups/\n/aggiornamenti/\n.env\n")
        (self.origin / "docker-compose.yml").write_text("services: {}\n")
        (self.origin / ".env.template").write_text("# prova\nPOSTGRES_PASSWORD=\n")
        (self.origin / "CHANGELOG.md").write_text("## v1.0.0 — 2026-01-01\n- prima\n")
        (self.origin / "VERSIONE").write_text(f"{VECCHIA}\n")
        self.git(self.origin, "init", "--quiet")
        self.git(self.origin, "add", "-A")
        self.git(self.origin, "commit", "--quiet", "-m", VECCHIA)
        self.git(self.origin, "tag", VECCHIA)
        (self.origin / "VERSIONE").write_text(f"{NUOVA}\n")
        (self.origin / "CHANGELOG.md").write_text(
            "## v1.1.0 — 2026-02-01\n- novità della seconda\n\n## v1.0.0 — 2026-01-01\n- prima\n"
        )
        self.git(self.origin, "commit", "--quiet", "-am", NUOVA)
        self.git(self.origin, "tag", NUOVA)
        self.git(self.origin.parent, "clone", "--quiet", str(self.origin), str(self.radice))
        self.git(self.radice, "checkout", "--quiet", "--detach", VECCHIA)
        (self.radice / ".env").write_text("POSTGRES_PASSWORD=prova\n")
        (self.radice / "aggiornamenti" / "log").mkdir(parents=True)

    # --- Stato del docker finto ---------------------------------------------------------------
    def stato(self) -> dict:
        return json.loads((self.finto / "docker.json").read_text())

    def scrivi_stato(self, stato: dict) -> None:
        (self.finto / "docker.json").write_text(json.dumps(stato))

    def imposta(self, **valori: object) -> None:
        self.scrivi_stato(self.stato() | valori)

    def chiamate(self) -> list[dict]:
        registro = self.finto / "chiamate.jsonl"
        if not registro.exists():
            return []
        return [json.loads(riga) for riga in registro.read_text().splitlines()]

    def indice(self, testo: str) -> int:
        """Posizione della prima chiamata a docker che contiene il testo."""
        for n, chiamata in enumerate(self.chiamate()):
            if testo in chiamata["c"]:
                return n
        raise AssertionError(f"nessuna chiamata con «{testo}»")

    def chiamato(self, testo: str) -> bool:
        return any(testo in chiamata["c"] for chiamata in self.chiamate())

    # --- Esecuzione ---------------------------------------------------------------------------
    def comando(self, web: bool) -> list[str]:
        opzioni = ["--si"]
        if web:
            opzioni += ["--stato-file", "aggiornamenti/stato.json", "--id", "7"]
            opzioni += ["--log", "aggiornamenti/log/prova.log"]
        return ["bash", str(self.radice / "scripts" / "aggiorna.sh"), *opzioni, NUOVA]

    def avvia(self, web: bool = True) -> subprocess.Popen:
        # Sessione a parte: i segnali arrivano a tutto il gruppo, come da systemd
        return subprocess.Popen(
            self.comando(web),
            cwd=self.radice,
            env=self.ambiente,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )

    def termina(self, processo: subprocess.Popen) -> tuple[int, str]:
        try:
            uscita, _ = processo.communicate(timeout=30)
        finally:
            if processo.poll() is None:
                os.killpg(processo.pid, signal.SIGKILL)
        return processo.returncode, uscita

    def aggiorna(self, web: bool = True) -> tuple[int, str]:
        return self.termina(self.avvia(web))

    def interrompi(self, su: str, segnale: signal.Signals, web: bool) -> tuple[int, str]:
        """Manda il segnale mentre il comando docker indicato è in corso."""
        self.imposta(blocca=su)
        processo = self.avvia(web)
        scadenza = time.monotonic() + 30
        while not (self.finto / "bloccato").exists():
            if processo.poll() is not None or time.monotonic() > scadenza:
                os.killpg(processo.pid, signal.SIGKILL)
                pytest.fail(f"lo script non è arrivato a «{su}»: {processo.communicate()[0]}")
            time.sleep(0.01)
        os.killpg(processo.pid, segnale)
        esito = self.termina(processo)
        self.imposta(blocca="")
        return esito

    # --- Osservazioni -------------------------------------------------------------------------
    def versione(self) -> str:
        return self.git(self.radice, "describe", "--tags", "--exact-match")

    def immagini(self, etichetta: str = "locale") -> dict:
        tag = self.stato()["tag"]
        return {nome: tag.get(f"{nome}:{etichetta}") for nome in ("tana", "tana-nginx")}

    def backup(self) -> list[Path]:
        return sorted((self.radice / "backups").glob("tana-db-*.sql.gz"))

    def passaggio(self) -> Path:
        return self.radice / "backups" / "passaggio-in-corso"

    def stato_web(self) -> dict:
        return json.loads((self.radice / "aggiornamenti" / "stato.json").read_text())

    def intatto(self) -> None:
        """Codice e immagini in uso sono quelli di prima, senza residui."""
        assert self.versione() == VECCHIA
        assert self.immagini() == VECCHIE
        assert self.immagini("nuova") == {"tana": None, "tana-nginx": None}
        assert list(self.temporanei.iterdir()) == []
        assert not self.passaggio().exists()


@pytest.fixture
def server(tmp_path: Path):
    finto = Server(tmp_path)
    yield finto
    # Mai sudo o systemctl, mai comandi docker non previsti
    assert not (finto.finto / "vietati").exists(), (finto.finto / "vietati").read_text()
    assert not (finto.finto / "imprevisti").exists(), (finto.finto / "imprevisti").read_text()


def test_aggiornamento_riuscito(server: Server) -> None:
    codice, uscita = server.aggiorna()
    assert codice == 0, uscita
    assert "novità della seconda" in uscita

    ordine = [
        server.indice("compose build --pull web"),
        server.indice("compose build --pull nginx"),
        server.indice("manutenzione attiva"),
        server.indice("pg_dump"),
        server.indice("image tag tana:nuova tana:locale"),
        server.indice("compose up"),
        server.indice("manutenzione disattiva"),
    ]
    assert ordine == sorted(ordine)

    # Fino alla fine del backup codice e immagini in uso non cambiano
    prima = server.chiamate()[: server.indice("pg_dump") + 1]
    sha_vecchio = server.git(server.radice, "rev-parse", f"{VECCHIA}^{{commit}}")
    for chiamata in prima:
        assert chiamata["head"] == sha_vecchio, chiamata
        assert chiamata["tag"]["tana:locale"] == VECCHIE["tana"], chiamata
        assert chiamata["tag"]["tana-nginx:locale"] == VECCHIE["tana-nginx"], chiamata

    assert server.versione() == NUOVA
    assert server.immagini() == NUOVE
    assert server.immagini("precedente") == VECCHIE
    assert server.immagini("nuova") == {"tana": None, "tana-nginx": None}
    assert not server.stato()["manutenzione"]
    assert not server.passaggio().exists()
    assert list(server.temporanei.iterdir()) == []
    (backup,) = server.backup()
    assert stat.S_IMODE(backup.stat().st_mode) & 0o007 == 0
    assert server.chiamato("manage.py dati_iniziali")
    web = server.stato_web()
    assert (web["esito"], web["id"], web["versione"]) == ("completato", 7, NUOVA)


def test_aggiornamento_riuscito_da_terminale(server: Server) -> None:
    codice, uscita = server.aggiorna(web=False)
    assert codice == 0, uscita
    assert server.versione() == NUOVA
    assert list(server.temporanei.iterdir()) == []


@pytest.mark.parametrize("disco", ["df-disco", "df-immagini"])
def test_spazio_insufficiente(server: Server, disco: str) -> None:
    (server.finto / disco).write_text("100")
    codice, uscita = server.aggiorna()
    assert codice == 1, uscita
    assert "Spazio insufficiente" in uscita
    assert not server.chiamato("compose build")
    assert not server.chiamato("manutenzione")
    assert server.stato_web()["esito"] == "fallito"
    server.intatto()


@pytest.mark.parametrize("servizio", ["web", "nginx"])
def test_costruzione_fallita(server: Server, servizio: str) -> None:
    server.imposta(build_fallisce=servizio)
    codice, uscita = server.aggiorna()
    assert codice == 1, uscita
    assert not server.chiamato("manutenzione")
    assert not server.chiamato("compose up")
    assert server.stato_web()["esito"] == "fallito"
    server.intatto()


def test_backup_fallito(server: Server) -> None:
    server.imposta(dump_fallisce=True)
    codice, uscita = server.aggiorna()
    assert codice == 1, uscita
    assert "Backup del database non riuscito" in uscita
    assert not server.stato()["manutenzione"]
    assert not server.chiamato("compose up")
    assert server.backup() == []
    assert server.stato_web()["esito"] == "fallito"
    server.intatto()


def test_versione_nuova_malata_database_invariato(server: Server) -> None:
    server.imposta(malate=[NUOVA])
    codice, uscita = server.aggiorna()
    assert codice == 1, uscita
    assert server.versione() == VECCHIA
    assert server.immagini() == VECCHIE
    assert server.stato()["contenitori"]["web"]["immagine"] == VECCHIE["tana"]
    assert not server.stato()["manutenzione"]
    assert not server.passaggio().exists()
    assert list(server.temporanei.iterdir()) == []
    # Il ritorno usa le immagini tenute da parte, senza ricostruire
    assert sum("compose build" in c["c"] for c in server.chiamate()) == 2
    web = server.stato_web()
    assert web["esito"] == "fallito"
    assert "database invariato" in web["messaggio"]


def test_versione_nuova_malata_database_migrato(server: Server) -> None:
    server.imposta(malate=[NUOVA], migra=NUOVA)
    codice, uscita = server.aggiorna()
    assert codice == 1, uscita
    assert server.versione() == VECCHIA
    assert server.immagini() == VECCHIE
    assert server.stato()["manutenzione"]
    assert not server.chiamato("manutenzione disattiva")
    assert server.chiamato("compose stop web scheduler")
    assert server.chiamato("compose up -d --no-deps nginx")
    assert set(server.stato()["contenitori"]) == {"db", "nginx"}
    assert not server.passaggio().exists()
    (backup,) = server.backup()
    web = server.stato_web()
    assert web["esito"] == "fallito"
    assert f"backups/{backup.name}" in web["messaggio"]
    assert f"backups/{backup.name}" in uscita


@pytest.mark.parametrize("web", [True, False], ids=["dal_web", "da_terminale"])
def test_sigterm_durante_costruzione(server: Server, web: bool) -> None:
    codice, uscita = server.interrompi("compose build --pull nginx", signal.SIGTERM, web)
    assert codice == 143, uscita
    assert not server.stato()["manutenzione"]
    assert not server.chiamato("manutenzione attiva")
    server.intatto()


@pytest.mark.parametrize("web", [True, False], ids=["dal_web", "da_terminale"])
def test_sigterm_durante_backup(server: Server, web: bool) -> None:
    server.interrompi("pg_dump", signal.SIGTERM, web)
    assert not server.stato()["manutenzione"]
    server.intatto()


def test_sigterm_durante_backup_non_lascia_un_dump_parziale(server: Server) -> None:
    codice, uscita = server.interrompi("pg_dump", signal.SIGTERM, web=False)
    assert codice == 143, uscita
    assert server.backup() == []


def test_sigkill_dopo_il_passaggio_lascia_il_segnale(server: Server) -> None:
    codice, uscita = server.interrompi("compose up", signal.SIGKILL, web=True)
    assert codice == -signal.SIGKILL, uscita
    testo = server.passaggio().read_text()
    assert f"da {VECCHIA} a {NUOVA}" in testo
    (backup,) = server.backup()
    assert backup.name in testo
    assert server.stato()["manutenzione"]
    # Rilanciato, rifiuta di ripartire
    codice, uscita = server.aggiorna()
    assert codice == 1, uscita
    assert "interrotto a metà" in uscita
    assert server.passaggio().read_text() == testo


def test_sigterm_dopo_il_passaggio_resta_in_manutenzione(server: Server) -> None:
    codice, uscita = server.interrompi("compose up", signal.SIGTERM, web=False)
    assert codice == 143, uscita
    assert server.passaggio().exists()
    assert server.stato()["manutenzione"]
    assert not server.chiamato("manutenzione disattiva")
    assert list(server.temporanei.iterdir()) == []


def test_passaggio_in_corso_non_tocca_nulla(server: Server) -> None:
    server.passaggio().parent.mkdir()
    server.passaggio().write_text("da v1.0.0 a v1.1.0\nbackup backups/x.sql.gz\n")
    stato_prima = server.stato()
    codice, uscita = server.aggiorna()
    assert codice == 1, uscita
    assert "interrotto a metà" in uscita
    assert server.stato() == stato_prima
    assert server.versione() == VECCHIA
    for vietato in ("compose build", "compose exec", "compose up", "image tag", "image rm"):
        assert not server.chiamato(vietato)
    assert server.passaggio().read_text().startswith("da v1.0.0")
    assert server.backup() == []
    assert list(server.temporanei.iterdir()) == []
    assert server.stato_web()["esito"] == "fallito"


@pytest.mark.parametrize("guasto", ["nessuno", "costruzione", "backup", "versione_malata"])
def test_gia_in_manutenzione_resta_in_manutenzione(server: Server, guasto: str) -> None:
    guasti: dict[str, dict] = {
        "nessuno": {},
        "costruzione": {"build_fallisce": "web"},
        "backup": {"dump_fallisce": True},
        "versione_malata": {"malate": [NUOVA]},
    }
    server.imposta(manutenzione=True, **guasti[guasto])
    codice, uscita = server.aggiorna()
    assert codice == (0 if guasto == "nessuno" else 1), uscita
    assert server.stato()["manutenzione"]
    assert not server.chiamato("manutenzione disattiva")


def test_contenitori_vecchi_ricreati(server: Server) -> None:
    server.imposta(non_ricrea="senza_forza")
    codice, uscita = server.aggiorna()
    assert codice == 0, uscita
    assert server.chiamato("compose up -d --force-recreate")
    contenitori = server.stato()["contenitori"]
    assert contenitori["web"]["immagine"] == NUOVE["tana"]
    assert contenitori["scheduler"]["immagine"] == NUOVE["tana"]
    assert contenitori["nginx"]["immagine"] == NUOVE["tana-nginx"]
    assert server.versione() == NUOVA


def test_contenitori_vecchi_che_restano_fanno_tornare_indietro(server: Server) -> None:
    server.imposta(non_ricrea="mai")
    codice, uscita = server.aggiorna()
    assert codice == 1, uscita
    assert server.chiamato("compose up -d --force-recreate")
    assert server.versione() == VECCHIA
    assert server.immagini() == VECCHIE
    assert not server.stato()["manutenzione"]
    assert not server.passaggio().exists()
    assert server.stato_web()["esito"] == "fallito"


@pytest.mark.parametrize("manca", ["tana:nuova", "tana-nginx:nuova"])
def test_passaggio_fallito_non_riprende_immagini_antiche(server: Server, manca: str) -> None:
    antiche = {"tana:precedente": "tana@v0.9.0", "tana-nginx:precedente": "tana-nginx@v0.9.0"}
    server.imposta(tag=server.stato()["tag"] | antiche, sparisce=manca)
    codice, uscita = server.aggiorna()
    assert codice == 1, uscita
    assert "passaggio" in server.stato_web()["messaggio"]
    assert not server.chiamato("compose up")
    assert not server.stato()["manutenzione"]
    server.intatto()


def test_variabile_nuova_mancante(server: Server) -> None:
    with (server.origin / ".env.template").open("a") as f:
        f.write("NUOVA_VARIABILE=\n")
    server.git(server.origin, "commit", "--quiet", "-am", "variabile")
    server.git(server.origin, "tag", "--force", NUOVA)
    codice, uscita = server.aggiorna()
    assert codice == 1, uscita
    assert "NUOVA_VARIABILE" in uscita
    assert not server.chiamato("compose build")
    assert not server.chiamato("manutenzione")
    assert server.stato_web()["esito"] == "fallito"
    server.intatto()
