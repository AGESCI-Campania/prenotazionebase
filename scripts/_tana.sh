# Funzioni specifiche di Tana condivise da installa.sh, aggiorna.sh e backup.sh — non eseguire
# direttamente. Modello: scripts/_plancia.sh di Plancia 3.0.
# shellcheck shell=bash

# Servizi che devono risultare healthy dopo l'avvio (tutti hanno un healthcheck)
# shellcheck disable=SC2034  # usata dagli script che includono questo file
SERVIZI_SALUTE=(db web scheduler nginx)

# uid/gid dell'utente che lancia gli script (il proprietario del repo, agesci): l'immagine
# crea l'utente del container con gli stessi, vedi Dockerfile e build.args nel compose.
APP_UID="$(id -u)"
APP_GID="$(id -g)"
export APP_UID APP_GID

# Esegue un comando Django nel container web in esecuzione
manage() {
	docker compose exec -T web uv run python manage.py "$@"
}

# Installa (o aggiorna) il backup notturno con la funzione comune del frontend. Orario annotato nel
# registro del contratto (INTEGRAZIONE.md § 6): diverso da quello degli altri progetti.
installa_backup_systemd() {
	installa_timer_systemd prenotazionebase-backup "backup di Tana" "*-*-* 03:00" \
		scripts/backup.sh prenotazionebase.service
}

# Costruisce le immagini una alla volta (Django, poi nginx): in parallelo il picco di memoria
# può far terminare la build per memoria esaurita su un server piccolo.
costruisci_immagini() {
	local servizio
	for servizio in web nginx; do
		docker compose build "$@" "$servizio" || return 1
	done
}

# Immagini costruite in locale (docker-compose.yml): prima di passare alla versione nuova si
# tengono quelle in uso con il tag "precedente", così il ritorno indietro non deve ricostruire.
IMMAGINI_LOCALI=(tana tana-nginx)
conserva_immagini() {
	local img
	for img in "${IMMAGINI_LOCALI[@]}"; do
		if docker image inspect "$img:locale" >/dev/null 2>&1; then
			docker image tag "$img:locale" "$img:precedente"
		fi
	done
}
# Costruisce le immagini della versione nuova da una cartella a parte ($1: il suo codice, con .env),
# con il tag "nuova": quelle in uso (tag "locale") non cambiano, quindi un riavvio del server nel
# frattempo fa ripartire la versione di prima. Poi scarica le immagini esterne.
costruisci_immagini_nuove() {
	local codice="$1" servizio
	local override="$codice/../immagini-nuove.yml"
	local compose=(docker compose --project-directory "$codice" -f "$codice/docker-compose.yml" -f "$override")
	printf 'services:\n  web:\n    image: tana:nuova\n  nginx:\n    image: tana-nginx:nuova\n' > "$override"
	for servizio in web nginx; do
		"${compose[@]}" build --pull "$servizio" || return 1
	done
	"${compose[@]}" pull --ignore-buildable --quiet \
		|| avviso "Pull delle immagini esterne non riuscito: uso quelle presenti."
}
# Le immagini nuove prendono il posto di quelle in uso (prima: conserva_immagini)
attiva_immagini_nuove() {
	local img
	for img in "${IMMAGINI_LOCALI[@]}"; do
		docker image inspect "$img:nuova" >/dev/null 2>&1 || return 1
	done
	for img in "${IMMAGINI_LOCALI[@]}"; do
		docker image tag "$img:nuova" "$img:locale" || return 1
	done
}
togli_immagini_nuove() {
	local img
	for img in "${IMMAGINI_LOCALI[@]}"; do
		docker image rm "$img:nuova" >/dev/null 2>&1 || true
	done
}
ripristina_immagini() {
	local img
	for img in "${IMMAGINI_LOCALI[@]}"; do
		docker image inspect "$img:precedente" >/dev/null 2>&1 || return 1
	done
	for img in "${IMMAGINI_LOCALI[@]}"; do
		docker image tag "$img:precedente" "$img:locale"
	done
}

# Come attendi_salute di _comune.sh, ma restituisce 1 invece di uscire (serve al rollback)
servizi_sani() {
	local timeout="$1"; shift
	local fine=$((SECONDS + timeout)) servizio id stato tutti_ok
	info "Attendo che i servizi siano healthy: $*"
	while (( SECONDS < fine )); do
		tutti_ok=1
		for servizio in "$@"; do
			id="$(docker compose ps -q "$servizio")"
			stato="$( [[ -n "$id" ]] && docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id" || echo assente)"
			if [[ "$stato" == "unhealthy" ]]; then
				# Docker lo dichiara solo dopo start_period e i tentativi del healthcheck: inutile aspettare
				avviso "Il servizio $servizio è unhealthy."
				docker compose ps >&2
				return 1
			fi
			[[ "$stato" == "healthy" ]] || tutti_ok=0
		done
		(( tutti_ok )) && { info "Tutti i servizi sono healthy."; return 0; }
		sleep 5
	done
	docker compose ps >&2
	return 1
}

# Elenca le credenziali esterne ancora vuote in .env (passi manuali residui)
credenziali_mancanti() {
	local v
	for v in SOCIAL_SESTANTE_CLIENT_ID SOCIAL_SESTANTE_CLIENT_SECRET EMAIL_HOST_USER EMAIL_HOST_PASSWORD ADMIN_EMAILS; do
		[[ -n "$(leggi_var "$v")" ]] || printf '%s\n' "$v"
	done
}

# Installa (o aggiorna) l'esecuzione degli aggiornamenti richiesti dal web (P-20, solo
# amministrazione, pagina Gestione › Aggiornamenti): Django scrive aggiornamenti/richiesta.json
# (bind mount), prenotazionebase-aggiorna.path lo vede e avvia prenotazionebase-aggiorna.service,
# che lancia scripts/esegui-aggiornamento.sh come proprietario del repo. Il container non ha mai
# accesso a Docker. Idempotente; senza sudo stampa il comando per l'amministratore.
installa_aggiornamenti_systemd() {
	local dir utente docker_bin cartella="/etc/systemd/system" tmp nome
	if ! command -v systemctl >/dev/null 2>&1 || [[ ! -d /run/systemd/system ]]; then
		avviso "systemd non disponibile: salto l'aggiornamento dal web."
		return 0
	fi
	dir="$(pwd -P)"
	utente="$(stat -c %U "$dir")"
	docker_bin="$(command -v docker)"
	tmp="$(mktemp -d)"
	cat > "$tmp/prenotazionebase-aggiorna.service" <<UNIT
# Generato da scripts/installa.sh / aggiorna.sh di ${dir} — non modificare a mano.
[Unit]
Description=AGESCI Campania - aggiornamento di Tana richiesto dal web
Wants=docker.service
After=docker.service prenotazionebase.service

[Service]
Type=oneshot
User=${utente}
WorkingDirectory=${dir}
Environment=PATH=$(dirname "$docker_bin"):/usr/local/bin:/usr/bin:/bin
ExecStart=${dir}/scripts/esegui-aggiornamento.sh
TimeoutStartSec=45min
UNIT
	cat > "$tmp/prenotazionebase-aggiorna.path" <<UNIT
# Generato da scripts/installa.sh / aggiorna.sh di ${dir} — non modificare a mano.
[Unit]
Description=AGESCI Campania - richieste di aggiornamento di Tana dal web

[Path]
PathExists=${dir}/aggiornamenti/richiesta.json
Unit=prenotazionebase-aggiorna.service

[Install]
WantedBy=paths.target
UNIT
	if cmp -s "$tmp/prenotazionebase-aggiorna.service" "$cartella/prenotazionebase-aggiorna.service" \
		&& cmp -s "$tmp/prenotazionebase-aggiorna.path" "$cartella/prenotazionebase-aggiorna.path" \
		&& systemctl is-enabled --quiet prenotazionebase-aggiorna.path 2>/dev/null; then
		rm -rf "$tmp"
		info "Aggiornamento dal web (prenotazionebase-aggiorna.path) già installato e aggiornato."
		return 0
	fi
	if (( EUID != 0 )) && ! sudo -n true 2>/dev/null; then
		rm -rf "$tmp"
		avviso "L'aggiornamento dal web (prenotazionebase-aggiorna.path) va installato o aggiornato da un amministratore:"
		avviso "  sudo bash -c 'cd ${dir} && source scripts/_comune.sh && source scripts/_tana.sh && installa_aggiornamenti_systemd'"
		return 0
	fi
	info "Installo l'aggiornamento dal web (prenotazionebase-aggiorna.path)."
	for nome in prenotazionebase-aggiorna.service prenotazionebase-aggiorna.path; do
		come_root install -m 644 "$tmp/$nome" "$cartella/$nome"
	done
	rm -rf "$tmp"
	come_root systemctl daemon-reload
	come_root systemctl enable --now --quiet prenotazionebase-aggiorna.path
}
