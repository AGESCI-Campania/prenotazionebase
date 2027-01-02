# Installazione di Tana sul server

Guida per l'amministratore del server, pensata per chi **non conosce il progetto**. Va seguita
dall'inizio alla fine alla prima installazione; i capitoli 13–14 servono anche dopo.

> Stato: provata il 17/11/2026 (F8) su una VM Ubuntu 26.04 pulita, con frontend simulato:
> installazione (§ 3–5), aggiornamento da terminale e dal web, ritorno automatico e manuale a
> una versione precedente, aggiornamento non riuscito con il database cambiato, backup e
> ripristino, avvio al boot. Restano da provare sul server vero Caddy, DNS, Sestante ed email.
> Ogni modifica a script, variabili, servizi o passi manuali aggiorna questa guida nello stesso
> commit.

Regole del server: [`INTEGRAZIONE.md` del frontend](https://raw.githubusercontent.com/AGESCI-Campania/agesci-campania-web-frontend/main/docs/INTEGRAZIONE.md)
e [`INTEGRAZIONE-SSO.md` di Sestante](https://raw.githubusercontent.com/AGESCI-Campania/sestante/main/docs/INTEGRAZIONE-SSO.md).
Stesso modello di installazione di Plancia 3.0.

## In breve

| | |
| --- | --- |
| Repo sul server | `/opt/prenotazionebase`, proprietario `agesci` (gruppo `docker`, senza sudo) |
| Indirizzo | `https://<TANA_HOST>` (es. `baseaiello.agescicampania.net`) |
| Ingresso | servizio `nginx` sulla rete `agesci-proxy`, alias `tana-nginx:80`; nessuna porta pubblicata |
| Servizi | `web` (Django + gunicorn), `scheduler` (scadenze automatiche), `nginx`, `db` (PostgreSQL 18) |
| Variabili | `/opt/prenotazionebase/.env` (da `.env.template`, `chmod 600`) |
| Avvio al boot | unit `prenotazionebase.service` dopo `agesci-campania-web-frontend.service` |
| Backup | ogni notte alle 03:00 (`prenotazionebase-backup.timer`) in `/opt/prenotazionebase/backups` |
| Versione | sempre una release (tag `vX.Y.Z`), aggiornata solo con `scripts/aggiorna.sh` |

## 1. Prerequisiti

- Server Ubuntu 26.04 con Docker e Docker Compose v2 (`docker compose version`).
- `agesci-campania-web-frontend` già installato in `/opt/agesci-campania-web-frontend`: esistono la
  rete `agesci-proxy` (`docker network inspect agesci-proxy`) e la unit
  `agesci-campania-web-frontend.service`.
- Utente `agesci` nel gruppo `docker`, senza sudo; un utente amministratore con sudo.
- Accesso al DNS di `agescicampania.net`.
- Accesso amministrativo a Sestante (`https://auth.agescicampania.net`) e al repo
  `AGESCI-Campania/sestante`.
- Casella mittente `@agescicampania.net` e credenziali SMTP (password per app o relay di Google
  Workspace).

## 2. DNS

Creare il record di `<TANA_HOST>` verso l'IP del server (A/AAAA, oppure CNAME verso il nome del
server). Verifica, da un computer qualsiasi:

```bash
dig +short <TANA_HOST>
```

Finché il DNS non punta al server Caddy non può ottenere il certificato.

## 3. Cartella e codice

Come **amministratore**:

```bash
sudo install -d -o agesci -g agesci /opt/prenotazionebase
```

Come **`agesci`** (mai con sudo o da root dentro `/opt/prenotazionebase`):

```bash
sudo -iu agesci
git clone https://github.com/AGESCI-Campania/prenotazionebase.git /opt/prenotazionebase
cd /opt/prenotazionebase
git checkout "$(git tag -l 'v[0-9]*' --sort=-v:refname | head -1)"   # ultima release
```

## 4. Installazione

Prima si prepara `.env` con l'indirizzo giusto, poi si lancia lo script:

```bash
cd /opt/prenotazionebase
cp .env.template .env && chmod 600 .env
vi .env          # ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS, BASE_URL con l'indirizzo scelto
TANA_ADMIN_EMAIL=<email-del-superutente> scripts/installa.sh
```

Lo script:

1. controlla i prerequisiti e la rete `agesci-proxy` (e che non lo si stia eseguendo da root);
2. crea `.env` da `.env.template` se manca e **genera i segreti vuoti** (`DJANGO_SECRET_KEY`,
   `POSTGRES_PASSWORD`), `chmod 600`; i valori già presenti non li tocca mai. Se si cambia
   `DJANGO_SECRET_KEY`, chi ha avuto l'account cancellato per inattività e si registra di nuovo non
   ritrova più da solo le vecchie prenotazioni (D-36);
3. avvisa se il repo non è su una release;
4. costruisce le immagini `tana:locale` e `tana-nginx:locale` (una alla volta), avvia lo stack e
   attende che tutti i servizi siano `healthy` (il primo avvio applica le migrazioni: qualche minuto);
5. imposta il dominio del `Site` Django dal primo valore di `ALLOWED_HOSTS` e crea i dati iniziali;
6. crea il **superutente di emergenza** (solo se non ne esiste uno) e ne mostra la password
   **una sola volta**: annotarla subito in un luogo sicuro;
7. installa le unit systemd (vedi § 5);
8. stampa i passi manuali residui e le variabili ancora vuote.

Lo script si può rilanciare: non rigenera segreti né superutenti già esistenti.

## 5. Avvio al boot e backup (amministratore)

`agesci` non è sudoer: lo script non può installare le unit e stampa i comandi da far eseguire a un
amministratore, del tipo:

```bash
sudo bash -c 'cd /opt/prenotazionebase && source scripts/_comune.sh && installa_servizio_systemd prenotazionebase agesci-campania-web-frontend.service'
sudo bash -c 'cd /opt/prenotazionebase && source scripts/_comune.sh && source scripts/_tana.sh && installa_backup_systemd'
```

Usare i comandi **stampati dallo script**, non questi esempi. Verifica:

```bash
systemctl status prenotazionebase prenotazionebase-backup.timer
systemctl list-dependencies --after prenotazionebase
```

## 6. Caddy (repo del frontend)

Nel repo `agesci-campania-web-frontend` aggiungere `caddy/sites/tana.caddy`:

```caddy
# Tana — Prenotazioni e sito della Base Scout «Gianni Sabatino»
# Repo: https://github.com/AGESCI-Campania/prenotazionebase
<TANA_HOST> {
	import comune
	reverse_proxy tana-nginx:80
}
```

e la riga del registro progetti in `docs/INTEGRAZIONE.md` (`Tana | <TANA_HOST> | tana-nginx:80 | — | 03:00`);
commit, push, poi sul server `/opt/agesci-campania-web-frontend/scripts/aggiorna.sh`. Verifica:

```bash
curl -I https://<TANA_HOST>/healthz/      # 200
curl -I http://<TANA_HOST>/               # redirect a https
```

Quando si spegne il vecchio sito Google (§ 12) si aggiunge anche il redirect da
`www.baseaiello.agescicampania.net`.

## 7. SSO Sestante

1. Il blueprint è in questo repo, `docs/sestante/provider-tana.yaml`: Andrea lo copia come
   `blueprints/provider-tana.yaml` nel repo `sestante`, lo aggiunge a `BLUEPRINTS` in
   `scripts/_sestante.sh` e lo applica con `scripts/aggiorna.sh` di Sestante.
2. Client ID e secret da <https://auth.agescicampania.net/if/admin/#/core/providers> → Tana → modifica.
3. In `/opt/prenotazionebase/.env`: `SOCIAL_SESTANTE_CLIENT_ID`, `SOCIAL_SESTANTE_CLIENT_SECRET`.
4. Facoltativo, **inviti su Sestante** (chi assegna un ruolo a una persona senza account Sestante
   le manda il link per crearlo, valido solo per Tana): da
   <https://auth.agescicampania.net/if/admin/#/core/tokens> copiare il token `svc-tana-inviti`
   (account di servizio creato dal blueprint `provider-tana.yaml` di Sestante) in
   `SESTANTE_INVITI_TOKEN`. Vuoto = nessun invito: la persona si fa creare l'account dalla
   segreteria regionale.
5. Facoltativo, **ruoli per Timone** (chi gestisce gli account di Sestante vede in Timone chi ha
   quali ruoli in Tana): **solo dopo aver pubblicato l'informativa** sul trattamento dei dati.
   Generare il token con `openssl rand -hex 32`, metterlo in `TIMONE_RUOLI_TOKEN` e consegnarlo in
   modo riservato a chi configura Timone (mai per email o chat). Vuoto = servizio spento. Per
   sostituirlo si cambia qui e in Timone.
6. `docker compose up -d` (ricrea i container: `restart` non rilegge `.env`).

Verifica del servizio per Timone, senza token: `404` se è spento, `401` se è attivo.

```bash
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://baseaiello.agescicampania.net/api/integrazioni/v1/ruoli
```

Callback registrata: `https://baseaiello.agescicampania.net/accounts/oidc/sestante/login/callback/`
(slug `tana`, issuer `https://auth.agescicampania.net/application/o/tana/`).

Come funziona l'accesso:
- account di gestione solo con il pulsante «SSO AGESCI Campania»: al primo accesso Tana collega
  l'utente esistente con la stessa email, altrimenti lo crea senza ruoli;
- i ruoli globali arrivano dai gruppi di Sestante a ogni login (`admin-multipiattaforma` →
  Amministratore, `segreteria` → Segreteria regionale, `tecnici` → Tecnico, che apre solo la pagina
  Aggiornamenti); gli altri ruoli li assegna la segreteria
  (Pattuglia e Redazione anche amministratore e responsabile, con l'invito su Sestante);
- chi entra con Sestante non ripete la MFA in Tana; il superutente di emergenza (login locale) deve
  attivare il TOTP al primo accesso e non può più disattivarlo;
- i richiedenti continuano a registrarsi con email e password.

## 8. Email

In `.env`: `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` (e, se diversi, host, porta, mittente),
`ADMIN_EMAILS` per le notifiche degli errori (indirizzi separati da virgola); poi
`docker compose up -d`. Con il relay di Google Workspace (`EMAIL_HOST=smtp-relay.gmail.com`)
impostare anche `EMAIL_EHLO` con il nome del server (es. `srv2.agescicampania.net`): senza, Tana si
presenta con il nome del container e il relay può rifiutarlo. Le variabili `EMAIL_*` configurano il mailer `default` di Django
(`MAILERS` in `config/settings/base.py`). Prova di invio:

```bash
docker compose exec web uv run python manage.py sendtestemail <indirizzo>
```

## 9. Primo accesso

1. `https://<TANA_HOST>/accounts/login/` con il superutente di emergenza; configurare subito la MFA.
2. Primo login con Sestante di un account di gestione.
3. Assegnazione dei ruoli locali (Pattuglia, Responsabile, Redazione) da `/gestione/utenti/`; gli
   utenti di gestione compaiono dopo il loro primo accesso con Sestante. Ogni ruolo è anche un
   gruppo con lo stesso nome; il permesso «Riceve le notifiche di gestione» è assegnato di default
   ad Amministratore e Responsabile e si sposta da `/django-admin/` → Gruppi (solo con il
   superutente di emergenza: i ruoli non entrano nell'admin Django).
4. Prove SSO del contratto: utente nuovo, utente esistente collegato per email, membro di
   `segreteria`, utente senza gruppi.

## 10. Configurazione iniziale nel backend

Da `/gestione/` → Configurazione: **IBAN, intestatario e causale del bonifico** (finché sono
vuoti l'email di approvazione non mostra le coordinate), orizzonte delle prenotazioni; da Listini e
versioni gli importi mancanti.

Sito della base, da `/cms/` (editor Wagtail: Redazione, Amministratore, Responsabile):
1. **Regolamento** (Info › Regolamento): nasce **in bozza** con il testo del regolamento di gennaio
   2023; va riletto, allineato alle regole di Tana (es. acconto entro 7 giorni) e **pubblicato**. A
   ogni pubblicazione Tana genera il PDF (archiviato in Documenti › Regolamento) e lo allega alle
   email di conferma; finché è in bozza la pagina non è visibile e non si allega nulla.
2. Testi segnati «Da completare» (storia, Gianni Sabatino, come arrivare, emergenze, negozi, info
   per chi è in base) e foto dei riquadri della home.
3. Impostazioni › Impostazioni del sito: email, telefono, Facebook, Instagram.

## 11. Import da SuperSaaS

Una volta sola, prima dell'avvio, con i due export CSV di SuperSaaS (calendari `prenotazioni` e
`campotende`). I CSV e il file di revisione contengono dati personali: copiarli **fuori dal repo**
(es. `/home/agesci/import/`, montata nel container con `-v`), mai in git, e cancellarli dopo l'import.

```bash
cd /opt/prenotazionebase
I=/home/agesci/import
# 1. Proposte: non scrive nel database, crea il file di revisione
docker compose run --rm -v $I:/import web uv run python manage.py import_supersaas \
  --accantonamento /import/prenotazioni.csv --tende /import/campotende.csv \
  --dry-run --report /import/revisione.xlsx --amministratori "Nome Cognome,email@..."
# 2. Revisione: correggere in Excel le colonne gialle (azione, categoria, stato, unione,
#    esclusiva, persone, tipo di uscita, referente). Le persone mancanti vanno indicate.
#    --amministratori: nome ed email con cui l'amministratore ha inserito righe per i gruppi;
#    quelle righe sono proposte senza referente (altrimenti finirebbero sul suo account).
# 3. Import: tutto o niente; si ferma con l'elenco delle righe da correggere
docker compose run --rm -v $I:/import web uv run python manage.py import_supersaas \
  --accantonamento /import/prenotazioni.csv --tende /import/campotende.csv \
  --apply --decisioni /import/revisione.xlsx
```

Sul server non c'è Excel: il file di revisione si corregge sul Mac (Excel o Numbers) e si
rimette al suo posto. Dal Mac, con l'indirizzo usato per `ssh` al posto di `<server>`:

```bash
# Copia del file di revisione sul Mac
scp agesci@<server>:/home/agesci/import/revisione.xlsx ~/Desktop/
# Correggere le colonne gialle e salvare in formato .xlsx (in Numbers: File › Esporta › Excel)
scp ~/Desktop/revisione.xlsx agesci@<server>:/home/agesci/import/revisione.xlsx
```

Poi il passo 3 sul server. Il file contiene dati personali: a import finito cancellare la copia
sul Mac (`rm ~/Desktop/revisione.xlsx`) e la cartella `/home/agesci/import/` sul server.

Le prenotazioni importate non hanno account: si collegano da sole quando il referente si registra
(o entra con Sestante) con la stessa email verificata. Gli importi sono ricalcolati con il listino e
segnati «da verificare» nelle note; acconti già versati e preventivi concordati si inseriscono dalla
gestione. Nessuna email parte durante l'import.

## 12. Spegnimento dei sistemi vecchi

- SuperSaaS: dopo l'import e le verifiche.
- Sito Google della base: tutti i contenuti devono essere già in Tana; poi si sposta il CNAME di
  `www.baseaiello.agescicampania.net` sul server e si aggiunge il redirect in Caddy.

## 13. Verifiche finali

- [ ] `https://<TANA_HOST>` risponde con certificato valido; HTTP reindirizza a HTTPS
- [ ] `docker compose ps`: tutti i servizi `healthy`
- [ ] login richiedente (registrazione email con verifica) e login Sestante
- [ ] caricamento di una ricevuta e download solo da chi ne ha diritto (dalla F3)
- [ ] email ricevute; PDF di preventivo, conferma e consuntivo generati; regolamento pubblicato con il suo PDF
- [ ] `systemctl status prenotazionebase-aggiorna.path` attivo; pagina Gestione › Aggiornamenti raggiungibile
- [ ] PWA: «Installa app» proposto dal browser su telefono
- [ ] backup notturno eseguito (`ls backups/`, `systemctl list-timers prenotazionebase-backup.timer`)
- [ ] `scripts/aggiorna.sh` senza versioni nuove: "Tana è già alla versione …"

## 14. Manutenzione

### Aggiornare a una nuova release

```bash
sudo -iu agesci
cd /opt/prenotazionebase && scripts/aggiorna.sh            # ultima release
cd /opt/prenotazionebase && scripts/aggiorna.sh v0.2.0     # una release precisa
```

Rifiuta di partire con modifiche locali, mostra le novità del `CHANGELOG.md`, si ferma se la release
chiede variabili nuove in `.env` (aggiungerle seguendo i commenti di `.env.template`) o se manca lo
spazio su disco. Poi:

1. **con Tana in funzione** costruisce le immagini nuove in una cartella temporanea; codice e immagini
   in uso non cambiano, quindi un riavvio del server fa ripartire la versione di prima;
2. mette Tana in manutenzione e fa il backup del database in `backups/` (ultimi 10, per 30 giorni);
3. passa a codice e immagini nuovi (quelle di prima restano come "precedenti"), avvia, attende
   `healthy` e controlla che risponda la versione nuova;
4. lancia `manage.py dati_iniziali` (crea solo i dati nuovi della release, es. gruppi e permessi, senza
   toccare quelli modificati dalla gestione) e toglie la manutenzione.

Durante la costruzione il server lavora di più e Tana può rallentare. Se qualcosa va storto prima del
punto 3, Tana resta alla versione di prima e la manutenzione si toglie da sola.

- Se la versione nuova non risponde **torna da sola** alla precedente.
- Se nel frattempo il database era già stato migrato **resta in manutenzione** e indica il backup da
  ripristinare (vedi sotto).

#### Passaggio dalla v1.0.15 o precedenti: timer del backup

Dopo questa release il backup notturno passa dalle 02:30 alle 03:00. **Solo per questo passaggio**
`aggiorna.sh` usa ancora le funzioni della versione vecchia e non segnala che il timer è cambiato:
ad aggiornamento finito un amministratore lancia una volta

```bash
sudo bash -c 'cd /opt/prenotazionebase && source scripts/_comune.sh && source scripts/_tana.sh && installa_backup_systemd'
systemctl list-timers prenotazionebase-backup.timer      # prossima esecuzione alle 03:00 circa
```

Dalle release successive `aggiorna.sh` usa subito le funzioni della versione nuova.

#### Aggiornamento interrotto a metà

Se il server si spegne durante il punto 3, resta il file `backups/passaggio-in-corso` (versioni e
backup fatto) e `aggiorna.sh` rifiuta di ripartire. Si completa così, con la versione nuova indicata
nel file:

```bash
sudo -iu agesci
cd /opt/prenotazionebase && cat backups/passaggio-in-corso
git checkout --force vX.Y.Z
bash -c 'source scripts/_comune.sh && source scripts/_tana.sh && costruisci_immagini'
docker compose up -d --wait
docker compose exec web uv run python manage.py dati_iniziali
docker compose exec web uv run python manage.py manutenzione disattiva
rm backups/passaggio-in-corso
```

Se la versione nuova non parte, tornare alla precedente con il backup indicato, come qui sotto.

#### Aggiornamento non riuscito con il database cambiato

`aggiorna.sh` ha già rimesso il codice e le immagini della versione precedente, fermato `web` e
`scheduler` e lasciato acceso `nginx`, che mostra la pagina di manutenzione. Si ripristina il backup
del database indicato nel messaggio (`backups/tana-db-…-pre-<versione>.sql.gz`) e si riparte:

```bash
sudo -iu agesci
cd /opt/prenotazionebase
docker compose exec -T db sh -c 'dropdb -U "$POSTGRES_USER" "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
gunzip -c backups/<file indicato> | docker compose exec -T db sh -c 'psql -q -U "$POSTGRES_USER" "$POSTGRES_DB"'
docker compose up -d --wait
docker compose exec web uv run python manage.py manutenzione disattiva
```

Il backup è stato fatto con la manutenzione già attiva: per questo l'ultimo comando serve sempre.
Poi segnalare il problema della release a chi la sviluppa, con il log dell'aggiornamento.

### Aggiornamento dal web (P-20)

Da `/gestione/aggiornamenti/` (amministrazione e ruolo Tecnico, con un accesso con Sestante negli ultimi 5 minuti) si
lancia lo stesso `aggiorna.sh` sull'ultima release, senza terminale. Come funziona, sul modello di
Plancia 3.0:

- Django scrive **solo** `aggiornamenti/richiesta.json` (bind mount di
  `/opt/prenotazionebase/aggiornamenti`); il container non ha accesso a Docker;
- la unit `prenotazionebase-aggiorna.path` (installata da `installa.sh` e `aggiorna.sh`, con sudo;
  senza, stampano il comando per l'amministratore) vede il file e avvia
  `prenotazionebase-aggiorna.service`, che esegue `scripts/esegui-aggiornamento.sh` come `agesci`;
- il runner sposta la richiesta in `in-corso.json`, lancia `scripts/aggiorna.sh --si --stato-file
  aggiornamenti/stato.json --id N --log aggiornamenti/log/…` e lascia l'esito in `stato.json`, che
  la pagina mostra (resta raggiungibile anche in manutenzione);
- log completi in `aggiornamenti/log/` (ultimi 20, e per non più di 180 giorni: i più vecchi li
  cancella il backup notturno). Un `in-corso.json` rimasto dopo un'interruzione
  blocca nuove richieste: controllare il log e rimuoverlo a mano.

Verifica dopo l'installazione: `systemctl status prenotazionebase-aggiorna.path`.

### Backup e ripristino

Archivio notturno (03:00, con un ritardo casuale fino a 5 minuti)
`backups/prenotazionebase-AAAAMMGG-HHMMSS.tar.gz` con `database.sql`, `env`, `versione` (la versione
di Tana che ha fatto il backup), `media.tar`, `privati.tar`. A mano: `scripts/backup.sh`.
Cartella e giorni di conservazione si cambiano in `.env` con `BACKUP_DIR` e `BACKUP_GIORNI`
(facoltative: senza, `backups/` e 14 giorni; con `BACKUP_GIORNI=0` resta solo l'ultimo archivio).
A backup riuscito lo stesso script cancella anche:

- gli archivi notturni di `BACKUP_GIORNI` giorni o più;
- le copie del database fatte da `aggiorna.sh` (`backups/tana-db-*.sql.gz`) di 30 giorni o più
  (`aggiorna.sh` ne tiene comunque al massimo 10);
- i log degli aggiornamenti (`aggiornamenti/log/aggiornamento-*.log`) di 180 giorni o più.

Fino alla v1.0.15 gli archivi si chiamavano `tana-AAAAMMGG-hhmmss-<versione>.tar.gz`: quelli rimasti
si cancellano da soli alla scadenza. Chi li copia altrove filtrando per nome deve aggiornare il filtro.
Archivi e dump contengono dati personali: li leggono solo `agesci` e il suo gruppo (`-rw-r-----`).
I dump di `aggiorna.sh` fatti fino alla v1.0.16 erano leggibili da tutti gli utenti del server: il
primo backup notturno dopo l'aggiornamento li sistema da solo.
La copia fuori dal server della cartella `backups/` è a cura dell'amministratore del server.

Ripristino (le istruzioni complete sono anche in testa a `scripts/backup.sh`):

```bash
mkdir /tmp/ripristino && tar -xzf backups/<archivio> -C /tmp/ripristino
docker compose stop web scheduler nginx
docker compose exec -T db sh -c 'dropdb -U "$POSTGRES_USER" "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
docker compose exec -T db sh -c 'psql -q -U "$POSTGRES_USER" "$POSTGRES_DB"' < /tmp/ripristino/database.sql
docker compose up -d --wait web
docker compose exec -T web tar -C /app -xf - < /tmp/ripristino/media.tar
docker compose exec -T web tar -C /app -xf - < /tmp/ripristino/privati.tar
docker compose up -d && rm -rf /tmp/ripristino
```

Per il backup del database fatto da `aggiorna.sh` (`backups/tana-db-*.sql.gz`) usare
`gunzip -c <file> | docker compose exec -T db sh -c 'psql -q -U "$POSTGRES_USER" "$POSTGRES_DB"'`
al posto del passo con `database.sql`. Su un server nuovo: copiare prima `env` dell'archivio in `.env`
(`chmod 600`) e lanciare `scripts/installa.sh`, così il database nasce con la stessa password.

### Manutenzione manuale

```bash
docker compose exec web uv run python manage.py manutenzione attiva --messaggio "Lavori in corso"
docker compose exec web uv run python manage.py manutenzione disattiva
docker compose stop          # ferma tutto; al boot successivo la unit lo riavvia
```

### Diagnostica

```bash
cd /opt/prenotazionebase
docker compose ps                               # stato e salute dei servizi
docker compose logs --tail 100 web scheduler    # gunicorn e scadenze
tail -F logs/tana.log                           # log Django (-F: segue anche la rotazione)
systemctl status prenotazionebase prenotazionebase-backup.timer
```

Dopo ogni modifica a `.env`: `docker compose up -d`.

### Registri

- `logs/tana.log`: lo ruota lo `scheduler` a ogni nuovo giorno, o quando supera 5 MB, in
  `logs/tana-AAAA-MM-GG.log` (se il nome esiste: `tana-AAAA-MM-GG-1.log`, `-2`, …). Con lo
  scheduler fermo il file non ruota. Non serve `logrotate` sul server.
- I file ruotati (compresi i vecchi `tana.log.1` … `tana.log.5`) si cancellano 180 giorni dopo
  l'ultima scrittura; se ne tengono al massimo 400.
- Lo `scheduler` cancella anche gli accessi registrati da django-axes dopo 180 giorni e le
  sessioni scadute.
- Il registro degli accessi dell'nginx interno (`docker compose logs nginx`) non contiene
  indirizzi IP, browser né pagina di provenienza.
