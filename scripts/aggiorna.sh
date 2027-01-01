#!/usr/bin/env bash
# Aggiorna Tana a una release (tag vX.Y.Z) — stesso modello di Plancia 3.0:
# novità dal CHANGELOG.md, controllo delle variabili nuove e dello spazio, costruzione delle
# immagini in una cartella a parte con Tana in funzione, poi manutenzione, backup del database,
# passaggio a codice e immagini nuovi, avvio e attesa "healthy". Fino al backup codice e immagini
# in uso non cambiano. Se la versione nuova non parte si torna da soli alla precedente; se nel
# frattempo il database è stato migrato, si resta in manutenzione e si indica il backup.
#
# Uso:  scripts/aggiorna.sh                 # l'ultima release (tag vX.Y.Z più alto)
#       scripts/aggiorna.sh v0.2.0          # una release precisa
#       scripts/aggiorna.sh --si v0.2.0     # senza domande (es. aggiornamento avviato dal web, P-20)
#
# --si               non chiede conferme
# --stato-file FILE  scrive l'avanzamento in JSON (per l'aggiornamento dal web, P-20 della specifica)
# --id N             id della richiesta dal web, riportato nel file di stato
# --log FILE         copia anche qui tutto l'output (le ultime righe finiscono nel file di stato)
#
# Il repo resta in "detached HEAD" sul tag installato (ammesso dal § 3 di INTEGRAZIONE.md del
# frontend, come Plancia 3.0; vedi docs/installazione.md). Eseguire come proprietario del repo
# (agesci), mai root.
set -euo pipefail

RADICE="${TANA_RADICE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
# git checkout sostituisce questo file mentre bash lo sta leggendo: si esegue da una copia.
if [[ -z "${TANA_RADICE:-}" ]]; then
	copia="$(mktemp)"
	cp "${BASH_SOURCE[0]}" "$copia"
	TANA_RADICE="$RADICE" TANA_COPIA="$copia" exec bash "$copia" "$@"
fi
CANTIERE=""                      # cartella temporanea con il codice della versione nuova
GIA_IN_MANUTENZIONE=false
MANUTENZIONE_DA_TOGLIERE=false   # true da quando la mette questo script fino al passaggio
togli_manutenzione() {
	MANUTENZIONE_DA_TOGLIERE=false
	$GIA_IN_MANUTENZIONE && return 0
	manage manutenzione disattiva >/dev/null \
		|| avviso "Togli la manutenzione con: docker compose exec web uv run python manage.py manutenzione disattiva"
}
# Comunque finisca: via i file temporanei e, se la versione nuova non è ancora entrata in uso, via
# anche la manutenzione (Tana è ancora quella di prima).
# shellcheck disable=SC2329  # chiamata dal trap
alla_fine() {
	if $MANUTENZIONE_DA_TOGLIERE; then togli_manutenzione || true; fi
	if [[ -n "$CANTIERE" ]]; then
		togli_immagini_nuove
		rm -rf "$CANTIERE"
	fi
	rm -f "${TANA_COPIA:-}" "${PARZIALE:-}"
}
trap alla_fine EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
cd "$RADICE"
source scripts/_comune.sh
source scripts/_tana.sh

CONFERMA=true
VERSIONE=""
STATO_FILE=""
ID_RICHIESTA="null"
LOG_FILE=""

uso() { sed -n '2,20p' "$RADICE/scripts/aggiorna.sh" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
while [[ $# -gt 0 ]]; do
	case "$1" in
		--si) CONFERMA=false; shift ;;
		--stato-file) STATO_FILE="${2:?}"; shift 2 ;;
		--id) ID_RICHIESTA="${2:?}"; shift 2 ;;
		--log) LOG_FILE="${2:?}"; shift 2 ;;
		-h|--help) uso 0 ;;
		-*) avviso "Opzione sconosciuta: $1"; uso 1 ;;
		*) VERSIONE="$1"; shift ;;
	esac
done
[[ "$ID_RICHIESTA" == "null" || "$ID_RICHIESTA" =~ ^[0-9]+$ ]] || errore "--id non valido."
if [[ -n "$LOG_FILE" ]]; then
	mkdir -p "$(dirname "$LOG_FILE")"
	# tee ignora i segnali: se systemd ferma tutto il gruppo, la pulizia finale deve poter scrivere
	exec > >(trap '' HUP INT TERM; exec tee -a "$LOG_FILE") 2>&1
fi

richiedi_comandi docker git gzip
[[ -f .env ]] || errore ".env mancante: eseguire prima scripts/installa.sh"
docker network inspect "$RETE_PROXY" >/dev/null 2>&1 || errore "Rete $RETE_PROXY mancante."
[[ -z "$STATO_FILE" ]] || richiedi_comandi python3

# --- Stato per la pagina web (scrittura atomica) --------------------------------------------
# stato <fase> <messaggio> [percentuale] [esito]
stato() {
	[[ -n "$STATO_FILE" ]] || return 0
	STATO_ID="$ID_RICHIESTA" STATO_VERSIONE="$VERSIONE" STATO_FASE="$1" STATO_MESSAGGIO="$2" \
	STATO_PERCENTUALE="${3:-}" STATO_ESITO="${4:-}" STATO_LOG="$LOG_FILE" \
	python3 - "$STATO_FILE" <<'PY'
import datetime, json, os, sys, tempfile
destinazione = sys.argv[1]
e = os.environ
righe = []
if e["STATO_LOG"] and os.path.exists(e["STATO_LOG"]):
    with open(e["STATO_LOG"], encoding="utf-8", errors="replace") as f:
        righe = [r.rstrip("\n") for r in f.readlines()[-200:]]
dati = {
    "id": None if e["STATO_ID"] == "null" else int(e["STATO_ID"]),
    "versione": e["STATO_VERSIONE"],
    "fase": e["STATO_FASE"][:40],
    "messaggio": e["STATO_MESSAGGIO"][:500],
    "percentuale": int(e["STATO_PERCENTUALE"]) if e["STATO_PERCENTUALE"] else None,
    "esito": e["STATO_ESITO"] or None,
    "aggiornato_at": datetime.datetime.now().astimezone().isoformat(),
    "log": righe,
}
cartella = os.path.dirname(os.path.abspath(destinazione))
fd, tmp = tempfile.mkstemp(dir=cartella, prefix=".stato-")
with os.fdopen(fd, "w", encoding="utf-8") as f:
    json.dump(dati, f, ensure_ascii=False)
os.chmod(tmp, 0o664)
os.replace(tmp, destinazione)
PY
}
# Errore fatale prima di aver toccato qualcosa: stato "fallito" ed uscita.
fallisci() {
	stato fine "$1" "" fallito
	errore "$1"
}
chiedi() {
	$CONFERMA || return 0
	local risposta
	read -r -p "$1 [s/N] " risposta
	[[ "$risposta" =~ ^[sS] ]]
}
# La versione $1 è successiva alla $2? (X.Y.Z)
dopo() {
	[[ "$1" != "$2" && "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -1)" == "$1" ]]
}
# Sezioni di CHANGELOG.md (della versione nuova) dopo l'installata, fino alla nuova.
novita() {
	local da="$1" a="$2" elenco="" v registro
	registro="$(git show "$VERSIONE:CHANGELOG.md" 2>/dev/null)" || return 0
	while read -r v; do
		if dopo "$v" "$da" && ! dopo "$v" "$a"; then elenco+=" $v "; fi
	done < <(sed -n 's/^## v\{0,1\}\([0-9][0-9.]*\).*/\1/p' <<<"$registro")
	[[ -n "$elenco" ]] || return 0
	awk -v elenco="$elenco" '
		/^## v?[0-9]/ { v = $2; sub(/^v/, "", v); dentro = index(elenco, " " v " ") > 0 }
		dentro { print }
	' <<<"$registro"
}
# Migrazioni registrate nel database: servono a capire se l'aggiornamento lo ha cambiato.
migrazioni() {
	# shellcheck disable=SC2016  # variabili espanse nel container db
	docker compose exec -T db sh -c \
		'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -c "select app, name from django_migrations order by 1, 2"'
}

# MB liberi sul disco di una cartella (niente se non si può leggere)
liberi() { df -Pm "$1" 2>/dev/null | awk 'NR == 2 { print $4 }'; }
# C'è spazio per il backup (il doppio dell'ultimo, più 300 MB) e per le immagini nuove?
SPAZIO_IMMAGINI=2048
MOTIVO_SPAZIO=""
basta_lo_spazio() {
	local ultimo servono=300 disco
	ultimo="$(find backups -maxdepth 1 -name 'tana-db-*.sql.gz' 2>/dev/null | sort | tail -n 1)"
	[[ -z "$ultimo" ]] || servono=$((servono + $(wc -c < "$ultimo") * 2 / 1048576))
	disco="$(liberi .)"
	if [[ -n "$disco" ]] && (( disco < servono )); then
		MOTIVO_SPAZIO="per il backup servono $servono MB e ce ne sono $disco"
		return 1
	fi
	disco="$(liberi "$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || echo .)")"
	if [[ -n "$disco" ]] && (( disco < SPAZIO_IMMAGINI )); then
		MOTIVO_SPAZIO="per le immagini servono $SPAZIO_IMMAGINI MB e ce ne sono $disco"
		return 1
	fi
}
# Servizi con l'immagine cambiata ma ancora nel container di prima ($1: «servizio id» per riga):
# risponderebbe la versione vecchia al posto della nuova.
contenitori_vecchi() {
	local servizio id img
	while read -r servizio id; do
		case "$servizio" in web|scheduler) img=tana ;; nginx) img=tana-nginx ;; *) continue ;; esac
		[[ -n "$id" && "$(docker compose ps -q "$servizio" 2>/dev/null)" == "$id" ]] || continue
		[[ "$(docker image inspect -f '{{.Id}}' "$img:locale" 2>/dev/null)" \
			== "$(docker image inspect -f '{{.Id}}' "$img:precedente" 2>/dev/null)" ]] || echo "$servizio"
	done <<<"$1"
}
contenitori() {
	local servizio
	for servizio in web scheduler nginx; do
		echo "$servizio $(docker compose ps -q "$servizio" 2>/dev/null || true)"
	done
}
# Presente solo dal passaggio alla versione nuova fino all'esito: se resta, l'aggiornamento si è
# interrotto a metà (es. server spento) e non va né ripetuto né dato per riuscito.
PASSAGGIO="backups/passaggio-in-corso"

# --- Quale versione ----------------------------------------------------------------------------
stato presa_in_carico "Controllo della versione richiesta" 5
if [[ -e "$PASSAGGIO" ]]; then
	fallisci "Un aggiornamento si è interrotto a metà ($(tr '\n' ' ' < "$PASSAGGIO")): completarlo come in docs/installazione.md, «Aggiornamento interrotto a metà»."
fi
richiedi_albero_pulito
git fetch --tags --force --quiet || fallisci "Non riesco a scaricare le versioni da GitHub (git fetch)."
if [[ -z "$VERSIONE" ]]; then
	VERSIONE="$(git tag -l 'v[0-9]*' --sort=-v:refname | head -1)"
	[[ -n "$VERSIONE" ]] || fallisci "Nessuna release trovata (tag vX.Y.Z)."
fi
[[ "$VERSIONE" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || fallisci "Versione non valida: $VERSIONE (atteso vX.Y.Z)."
git rev-parse -q --verify "refs/tags/$VERSIONE" >/dev/null || fallisci "La release $VERSIONE non esiste."
PRIMA="$(git rev-parse HEAD)"
NOME_PRIMA="$(git describe --tags --exact-match 2>/dev/null || git rev-parse --short HEAD)"
if [[ "$(git rev-parse "$VERSIONE^{commit}")" == "$PRIMA" ]]; then
	info "Tana è già alla versione $VERSIONE."
	stato fine "Tana è già alla versione $VERSIONE." 100 completato
	exit 0
fi
INSTALLATA="$(git describe --tags --abbrev=0 --match 'v[0-9]*' "$PRIMA" 2>/dev/null || true)"
if [[ -n "$INSTALLATA" ]] && ! dopo "${VERSIONE#v}" "${INSTALLATA#v}"; then
	avviso "La $VERSIONE non è successiva alla versione installata ($INSTALLATA)."
	$CONFERMA || fallisci "Dal web si può solo passare a una versione successiva."
	chiedi "Tornare comunque alla $VERSIONE?" || exit 1
fi
info "Aggiornamento da $NOME_PRIMA a $VERSIONE."
NOVITA="$(novita "${INSTALLATA#v}" "${VERSIONE#v}")"
if [[ -n "$NOVITA" ]]; then
	info "Cosa cambia dalla ${INSTALLATA:-versione installata} alla $VERSIONE:"
	echo "$NOVITA"
fi
echo "Note della release: https://github.com/AGESCI-Campania/prenotazionebase/releases/tag/$VERSIONE"

# Variabili nuove richieste dalla versione nuova: si controllano prima di toccare qualcosa.
mancanti="$(comm -23 \
	<(git show "$VERSIONE:.env.template" | sed -n 's/^\([A-Z0-9_]*\)=.*/\1/p' | sort -u) \
	<(sed -n 's/^\([A-Z0-9_]*\)=.*/\1/p' .env | sort -u))"
if [[ -n "$mancanti" ]]; then
	avviso "La $VERSIONE richiede variabili nuove in .env (vedi i commenti in .env.template):"
	# shellcheck disable=SC2001
	sed 's/^/      /' <<<"$mancanti" >&2
	fallisci "Aggiungere a .env: $(tr '\n' ' ' <<<"$mancanti")e rilanciare l'aggiornamento."
fi
chiedi "Aggiornare ora a $VERSIONE?" || exit 1
basta_lo_spazio || fallisci "Spazio insufficiente sul server: $MOTIVO_SPAZIO. Tana resta alla $NOME_PRIMA, senza interruzioni."

# --- La versione nuova, costruita con Tana in funzione -------------------------------------------
stato costruzione "Costruzione della $VERSIONE (qualche minuto, Tana resta in funzione)" 15
info "Costruisco la $VERSIONE: Tana resta in funzione."
CANTIERE="$(mktemp -d)"
CODICE="$CANTIERE/codice"
mkdir -m 755 "$CODICE"
# Stessi permessi di un checkout, così le immagini sono identiche
git -c tar.umask=022 archive "$VERSIONE" | tar -xf - -C "$CODICE" \
	|| fallisci "Non riesco a preparare il codice della $VERSIONE: resto alla $NOME_PRIMA."
ln -s "$RADICE/.env" "$CODICE/.env"   # serve a compose; .dockerignore lo tiene fuori dalle immagini
# Le funzioni caricate all'avvio sono della versione precedente: da qui valgono quelle nuove
# (es. unit systemd o immagini cambiate dalla release)
source "$CODICE/scripts/_comune.sh"
source "$CODICE/scripts/_tana.sh"
costruisci_immagini_nuove "$CODICE" \
	|| fallisci "La costruzione della $VERSIONE non è riuscita: Tana resta alla $NOME_PRIMA, senza interruzioni."

# --- Manutenzione e backup ---------------------------------------------------------------------
stato manutenzione "Attivo la manutenzione" 55
if [[ "$(manage manutenzione stato 2>/dev/null | tail -n 1)" == "attiva" ]]; then
	GIA_IN_MANUTENZIONE=true
	info "Tana era già in manutenzione: resterà così alla fine."
else
	MANUTENZIONE_DA_TOGLIERE=true
	manage manutenzione attiva --messaggio "Aggiornamento di Tana a $VERSIONE in corso." >/dev/null \
		|| avviso "Non riesco ad attivare la manutenzione: proseguo senza."
fi

stato backup "Backup del database" 60
mkdir -p backups aggiornamenti
BACKUP="backups/tana-db-$(date +%Y%m%d-%H%M%S)-pre-${VERSIONE#v}.sql.gz"
# Nome provvisorio fino alla fine: un dump interrotto non deve sembrare un backup
PARZIALE="backups/.$(basename "$BACKUP").parziale"
info "Backup del database in $BACKUP"
# Contiene dati personali: leggibile solo da proprietario e gruppo, come gli archivi di backup.sh.
# umask solo qui: per tutto lo script cambierebbe anche i permessi del codice copiato nelle immagini
# shellcheck disable=SC2016  # variabili espanse nel container db
if ! docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' | (umask 027; gzip > "$PARZIALE"); then
	togli_manutenzione
	fallisci "Backup del database non riuscito: Tana resta alla $NOME_PRIMA."
fi
mv "$PARZIALE" "$BACKUP"
# Tengo gli ultimi 10 backup di aggiornamento
find backups -maxdepth 1 -name 'tana-db-*.sql.gz' | sort -r | tail -n +11 | xargs rm -f
MIGRAZIONI_PRIMA="$(migrazioni)"

# --- Passaggio alla versione nuova ---------------------------------------------------------------
stato passaggio "Passo alla $VERSIONE" 70
CONTENITORI_PRIMA="$(contenitori)"
# Da qui il database può cambiare: la manutenzione si toglie solo quando una versione risponde
MANUTENZIONE_DA_TOGLIERE=false
printf 'da %s a %s\nbackup %s\n' "$NOME_PRIMA" "$VERSIONE" "$BACKUP" > "$PASSAGGIO"
conserva_immagini
if ! attiva_immagini_nuove || ! git -c advice.detachedHead=false checkout --quiet "$VERSIONE"; then
	git -c advice.detachedHead=false checkout --quiet --force "$PRIMA"
	ripristina_immagini || true
	rm -f "$PASSAGGIO"
	togli_manutenzione
	fallisci "Il passaggio alla $VERSIONE non è riuscito: Tana resta alla $NOME_PRIMA."
fi
stato avvio "Avvio della $VERSIONE (migrazioni del database comprese)" 75
docker compose up -d --remove-orphans || true
stato verifica "Attendo che tutti i servizi rispondano" 85
SANI=false
if servizi_sani 600 "${SERVIZI_SALUTE[@]}"; then
	SANI=true
	vecchi="$(contenitori_vecchi "$CONTENITORI_PRIMA")"
	if [[ -n "$vecchi" ]]; then
		avviso "Rispondono ancora i container della $NOME_PRIMA ($(tr '\n' ' ' <<<"$vecchi")): li ricreo."
		docker compose up -d --force-recreate --remove-orphans || true
		servizi_sani 600 "${SERVIZI_SALUTE[@]}" && [[ -z "$(contenitori_vecchi "$CONTENITORI_PRIMA")" ]] || SANI=false
	fi
fi
if $SANI; then
	# Dati iniziali della release (es. gruppi e permessi nuovi): idempotente, crea solo ciò che
	# manca e non sovrascrive le modifiche della gestione. Un errore qui non annulla l'aggiornamento.
	manage dati_iniziali | tail -n 1 \
		|| avviso "Dati iniziali non aggiornati: rilancia docker compose exec web uv run python manage.py dati_iniziali"
	rm -f "$PASSAGGIO"
	togli_manutenzione
	docker image prune -f >/dev/null || true
	# Unit systemd: idempotenti, senza sudo stampano il comando per l'amministratore
	installa_servizio_systemd prenotazionebase "$UNIT_PROXY"
	installa_backup_systemd
	installa_aggiornamenti_systemd
	info "Fatto: Tana è alla versione $VERSIONE. Backup del database: $BACKUP"
	stato fine "Tana è alla versione $VERSIONE." 100 completato
	exit 0
fi

# --- Non risponde: torno alla versione precedente -----------------------------------------------
stato rollback "La $VERSIONE non risponde: torno alla $NOME_PRIMA" 90
avviso "La $VERSIONE non risponde: torno alla $NOME_PRIMA."
docker compose logs --tail 40 web || true
CAMBIATO=false
[[ "$(migrazioni)" != "$MIGRAZIONI_PRIMA" ]] && CAMBIATO=true
git -c advice.detachedHead=false checkout --quiet "$PRIMA"
if $CAMBIATO; then
	# Immagini della versione precedente (coerenti con il codice appena ripristinato), web e
	# scheduler fermi (senza riavvii continui) e nginx acceso con la pagina di manutenzione:
	# al riavvio, dopo il ripristino del backup, parte la versione precedente.
	# shellcheck disable=SC2119
	ripristina_immagini || costruisci_immagini || avviso "Non riesco a ripristinare le immagini della $NOME_PRIMA: costruirle con docker compose build web nginx."
	docker compose stop web scheduler || true
	docker compose up -d --no-deps nginx || true
	rm -f "$PASSAGGIO"
	messaggio="La $VERSIONE ha già cambiato il database: prima di riavviare la $NOME_PRIMA ripristinare il backup $BACKUP (vedi docs/installazione.md, «Aggiornamento non riuscito con il database cambiato»). Tana resta in manutenzione."
	avviso "$messaggio"
	stato fine "$messaggio" "" fallito
	exit 1
fi
# Le immagini della versione precedente sono ancora lì (conserva_immagini): niente build.
# shellcheck disable=SC2119
if ! ripristina_immagini && ! costruisci_immagini; then
	rm -f "$PASSAGGIO"
	stato fine "Non riesco a ripristinare la $NOME_PRIMA: Tana resta in manutenzione. Backup: $BACKUP" "" fallito
	errore "Non riesco a ripristinare la $NOME_PRIMA. Backup: $BACKUP"
fi
rm -f "$PASSAGGIO"
docker compose up -d --remove-orphans || true
if servizi_sani 600 "${SERVIZI_SALUTE[@]}"; then
	togli_manutenzione
	stato fine "Aggiornamento non riuscito: Tana è tornata alla $NOME_PRIMA (database invariato)." "" fallito
	avviso "Tana è di nuovo alla $NOME_PRIMA e risponde. Il database non era cambiato."
else
	stato fine "Né la $VERSIONE né la $NOME_PRIMA rispondono: Tana resta in manutenzione. Backup: $BACKUP" "" fallito
	avviso "Neanche la $NOME_PRIMA risponde: Tana resta in manutenzione. Backup: $BACKUP"
fi
exit 1
