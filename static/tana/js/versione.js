// Versione «Server» nel piè di pagina: nelle pagine rimaste aperte si aggiorna ogni 15 minuti e
// quando si torna sulla scheda. «App» resta quella con cui la pagina è stata aperta.
const server = document.querySelector("[data-versione-server]");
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
    if (versione) server.textContent = versione;
  } catch {
    // senza rete: si riprova al prossimo giro
  }
}

if (server) {
  document.addEventListener("visibilitychange", controlla);
  setInterval(controlla, OGNI_MS);
}
