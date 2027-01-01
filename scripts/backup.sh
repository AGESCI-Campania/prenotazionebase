#!/usr/bin/env bash
# Backup completo di Tana in un unico archivio: dump del database, .env (contiene
# DJANGO_SECRET_KEY e le credenziali di Sestante), media pubblici di Wagtail e allegati privati
# (ricevute), più il file "versione" con la versione di Tana. Eseguito ogni notte dal timer systemd
# prenotazionebase-backup.timer; si può lanciare anche a mano. Regole: § 3 del contratto del
# frontend. Modello: scripts/backup.sh di Plancia 3.0.
#
# Ripristino. Su un server nuovo copiare prima env dell'archivio in .env (chmod 600) e poi
# lanciare scripts/installa.sh: così il database nasce con la stessa POSTGRES_PASSWORD.
#   mkdir /tmp/ripristino && tar -xzf <archivio> -C /tmp/ripristino
#   docker compose stop web scheduler nginx
#   docker compose exec -T db sh -c 'dropdb -U "$POSTGRES_USER" "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
#   docker compose exec -T db sh -c 'psql -q -U "$POSTGRES_USER" "$POSTGRES_DB"' < /tmp/ripristino/database.sql
#   docker compose up -d --wait web
#   docker compose exec -T web tar -C /app -xf - < /tmp/ripristino/media.tar
#   docker compose exec -T web tar -C /app -xf - < /tmp/ripristino/privati.tar
#   docker compose up -d && rm -rf /tmp/ripristino
#
# Uso:  scripts/backup.sh
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/_comune.sh

richiedi_comandi docker tar gzip
[[ -f .env ]] || errore ".env mancante: Tana non è installata in $(pwd -P)."

dest="$(leggi_var BACKUP_DIR)"; dest="${dest:-backups}"
giorni="$(leggi_var BACKUP_GIORNI)"; giorni="${giorni:-14}"
[[ "$giorni" =~ ^[0-9]+$ ]] || errore "BACKUP_GIORNI non valido: $giorni"

# Archivi leggibili dal gruppo della cartella (es. l'utente del NAS che li scarica), non da altri
umask 027
mkdir -p "$dest"

nome="prenotazionebase-$(date +%Y%m%d-%H%M%S).tar.gz"
lavoro="$(mktemp -d)"
trap 'rm -rf "$lavoro"' EXIT

info "Dump del database."
# shellcheck disable=SC2016  # variabili espanse nel container db
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$lavoro/database.sql"
[[ -s "$lavoro/database.sql" ]] || errore "Dump del database vuoto."
cp .env "$lavoro/env"
# Versione di Tana che ha prodotto il dump: al ripristino serve la stessa, o una successiva
sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -n 1 > "$lavoro/versione"

info "Archivio i media pubblici e gli allegati privati."
docker compose exec -T web tar -C /app -cf - media > "$lavoro/media.tar"
docker compose exec -T web tar -C /app -cf - privati > "$lavoro/privati.tar"

info "Creo l'archivio $dest/$nome"
# Scritto con un nome nascosto e rinominato alla fine: chi sincronizza la cartella non vede
# mai un archivio a metà (escludere i file che iniziano con "." dalla sincronizzazione)
tar -czf "$dest/.$nome.parziale" -C "$lavoro" database.sql env versione media.tar privati.tar
mv "$dest/.$nome.parziale" "$dest/$nome"

# Si cancella solo qui, a backup nuovo riuscito. Età in minuti, con mezz'ora di
# margine: il timer parte con un ritardo casuale e una copia non deve durare una notte in più.
minuti() { printf '%s' "+$(($1 * 1440 - 30))"; }

# Archivi notturni di questo script (tana-2*: nome usato fino alla v1.0.15). Con BACKUP_GIORNI=0
# resta solo l'archivio appena fatto.
eta=()
if (( 10#$giorni > 0 )); then
	eta=(-mmin "$(minuti "$((10#$giorni))")")
fi
find "$dest" -maxdepth 1 \( -name 'prenotazionebase-2*.tar.gz' -o -name 'tana-2*.tar.gz' \) \
	! -name "$nome" "${eta[@]}" -delete
find "$dest" -maxdepth 1 \( -name '.prenotazionebase-*.parziale' -o -name '.tana-*.parziale' \) \
	-mmin +120 -delete

if [[ -d backups ]]; then
	# Copie del database fatte da aggiorna.sh: 30 giorni
	find backups -maxdepth 1 -type f -name 'tana-db-*.sql.gz' -mmin "$(minuti 30)" -delete
	# Quelle fatte fino alla v1.0.16 erano leggibili da tutti gli utenti del server
	find backups -maxdepth 1 -name 'tana-db-*.sql.gz' -perm /007 -exec chmod o-rwx {} +
fi

# Log degli aggiornamenti: 180 giorni
if [[ -d aggiornamenti/log ]]; then
	find aggiornamenti/log -maxdepth 1 -type f -name 'aggiornamento-*.log' -mmin "$(minuti 180)" -delete
fi

info "Backup completato: $dest/$nome ($(du -h "$dest/$nome" | cut -f1))."
