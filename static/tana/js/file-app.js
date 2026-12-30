// Nell'app installata su iPhone e iPad un file si apre a tutto schermo, senza modo di tornare
// indietro né di salvarlo (D-22). Lì il file si scarica qui e si offre con «Condividi», che
// permette anche di salvarlo. Altrove (browser, Android, computer) i link funzionano come sempre.
// Il file resta in memoria finché la finestra è aperta: nulla rimane sul dispositivo.
// Stesso funzionamento di segreteria-hirpinia (AGESCI Campania).

// Documenti del sito (Wagtail), PDF e ricevute delle prenotazioni. I moduli che producono un file
// (export) hanno invece l'attributo data-file.
const FILE = /^\/(documenti\/\d+\/.+|prenotazioni\/[^/]+\/(documenti\/[^/]+|ricevute\/\d+)\/)$/;

const finestra = document.getElementById("file-app");
const titolo = finestra.querySelector("h2");
const testo = finestra.querySelector("[role=status]");
const pulsante = finestra.querySelector("[data-condividi]");
let pronto = null; // il file da condividere, oppure la richiesta in corso

function mostra(intestazione, messaggio, conFile = false) {
  titolo.textContent = intestazione;
  testo.textContent = messaggio;
  pulsante.hidden = !conFile;
  if (!finestra.open) finestra.showModal();
}

function nomeDelFile(risposta) {
  const intestazione = risposta.headers.get("Content-Disposition") ?? "";
  const codificato = /filename\*=UTF-8''([^;]+)/i.exec(intestazione);
  try {
    if (codificato) return decodeURIComponent(codificato[1]);
  } catch {
    // Nome malformato: vale quello semplice o l'indirizzo
  }
  const semplice = /filename="?([^";]+)"?/i.exec(intestazione);
  if (semplice) return semplice[1].trim();
  return new URL(risposta.url).pathname.split("/").filter(Boolean).pop();
}

// La condivisione vuole un tocco suo: Safari la rifiuta se arriva dopo un'attesa
async function condividi() {
  const dati = { files: [pronto] };
  if (!navigator.canShare?.(dati)) {
    mostra("Il file", "Questo dispositivo non può condividere il file dall'app: apri la pagina dal browser.");
    return;
  }
  try {
    await navigator.share(dati);
    finestra.close();
  } catch (errore) {
    if (errore.name !== "AbortError") mostra("Il file", "Non è stato possibile condividere il file: riprova.", true);
  }
}

// Se al posto del file arriva una pagina (accesso scaduto, errori da leggere) si va lì
async function scarica(indirizzo, altrimenti) {
  const richiesta = {};
  pronto = richiesta;
  mostra("Scarico il file…", "Un momento.");
  try {
    const risposta = await fetch(indirizzo, { credentials: "same-origin" });
    if (pronto !== richiesta) return; // finestra chiusa durante l'attesa
    if ((risposta.headers.get("Content-Type") ?? "").startsWith("text/html")) {
      finestra.close();
      altrimenti();
      return;
    }
    if (!risposta.ok) throw new Error(`stato ${risposta.status}`);
    const contenuto = await risposta.blob();
    if (pronto !== richiesta) return;
    pronto = new File([contenuto], nomeDelFile(risposta), { type: contenuto.type });
    mostra("Il file è pronto", pronto.name, true);
  } catch {
    if (pronto === richiesta) {
      mostra("Il file", "Non è stato possibile scaricare il file: controlla la connessione e riprova.");
    }
  }
}

if (navigator.standalone === true && navigator.maxTouchPoints > 0) {
  pulsante.addEventListener("click", condividi);
  finestra.querySelector("[data-chiudi]").addEventListener("click", () => finestra.close());
  finestra.addEventListener("close", () => {
    pronto = null;
  });

  document.addEventListener("click", (evento) => {
    const link = evento.target.closest("a[href]");
    if (evento.defaultPrevented || !link) return;
    const url = new URL(link.href, location.href);
    if (url.origin !== location.origin || !FILE.test(url.pathname)) return;
    evento.preventDefault();
    scarica(url.href, () => location.assign(url.href));
  });

  // Solo moduli GET, come l'export: i dati stanno nell'indirizzo
  document.addEventListener("submit", (evento) => {
    const modulo = evento.target;
    if (evento.defaultPrevented || !modulo.matches("form[data-file]")) return;
    evento.preventDefault();
    const url = new URL(modulo.action, location.href);
    url.search = new URLSearchParams(new FormData(modulo, evento.submitter)).toString();
    scarica(url.href, () => location.assign(url.href));
  });
}
