// Versione «Server» nel piè di pagina: nelle pagine rimaste aperte si aggiorna ogni 15 minuti e
// quando si torna sulla scheda. «App» resta quella con cui la pagina è stata aperta; se sono
// diverse compare «Aggiorna», che ricarica la pagina (mai da sola: si perderebbe ciò che si scrive).
const server = document.querySelector("[data-versione-server]");
const app = document.querySelector("[data-versione-app]");
const aggiorna = document.querySelector("[data-versione-aggiorna]");
const OGNI_MS = 15 * 60_000;
const PAUSA_MS = 30_000;
let ultimo = performance.now();

async function controlla() {
  if (document.hidden || performance.now() - ultimo < PAUSA_MS) return;
  ultimo = performance.now();
  try {
    const risposta = await fetch(server.dataset.versioneServer, { cache: "no-store" });
    if (!risposta.ok) return; // manutenzione o accesso scaduto
    const { versione } = await risposta.json();
    if (!versione) return;
    server.textContent = versione;
    aggiorna.hidden = versione === app.textContent;
  } catch {
    // senza rete: si riprova al prossimo giro
  }
}

if (server) {
  // Sempre una lettura: non ripete l'invio di un modulo
  aggiorna.addEventListener("click", () => location.replace(location.pathname + location.search));
  document.addEventListener("visibilitychange", controlla);
  setInterval(controlla, OGNI_MS);
}
