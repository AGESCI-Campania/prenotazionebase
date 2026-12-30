// Installazione dell'app (D-22). Chrome, Edge e Samsung Internet dicono quando si può (evento
// beforeinstallprompt) e aprono la loro finestra; iPhone, iPad, Safari sul Mac e Firefox su
// Android no: lì si mostrano i passaggi. Mai se l'app è già aperta dalla sua icona.
// Stesso funzionamento di segreteria-hirpinia (AGESCI Campania).
const CHIAVE = "tana-invito-app-chiuso";
const GIORNI = 30;
const finestra = document.getElementById("installa-app");
let proposta = null; // l'evento del browser, da usare una volta sola

function installata() {
  return navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;
}

function istruzioni() {
  const chi = navigator.userAgent;
  // iPadOS si presenta come un Mac, ma ha lo schermo che si tocca
  if (/iPhone|iPad|iPod/.test(chi) || (/Macintosh/.test(chi) && navigator.maxTouchPoints > 1)) return "ios";
  if (/Android/.test(chi) && /Firefox\//.test(chi)) return "android";
  if (/Macintosh/.test(chi) && /Version\/[\d.]+ Safari\//.test(chi)) return "mac";
  return "";
}

function chiusoDaPoco() {
  try {
    const quando = Date.parse(localStorage.getItem(CHIAVE) ?? "");
    return !Number.isNaN(quando) && Date.now() - quando < GIORNI * 86400000;
  } catch {
    return false;
  }
}

function aggiorna() {
  const si = !installata() && (proposta !== null || istruzioni() !== "");
  for (const voce of document.querySelectorAll("[data-app-installabile]")) voce.hidden = !si;
  for (const invito of document.querySelectorAll("[data-app-invito]")) invito.hidden = !si || chiusoDaPoco();
}

async function installa() {
  if (proposta) {
    const daUsare = proposta;
    proposta = null;
    daUsare.prompt();
    await daUsare.userChoice;
    aggiorna();
    return;
  }
  for (const parte of finestra.querySelectorAll("[data-istruzioni]")) {
    parte.hidden = parte.dataset.istruzioni !== istruzioni();
  }
  finestra.showModal();
}

addEventListener("beforeinstallprompt", (evento) => {
  evento.preventDefault();
  proposta = evento;
  aggiorna();
});
addEventListener("appinstalled", () => {
  proposta = null;
  aggiorna();
});

document.addEventListener("click", (evento) => {
  if (evento.target.closest("[data-installa-app]")) {
    installa();
  } else if (evento.target.closest("[data-app-invito-chiudi]")) {
    try {
      localStorage.setItem(CHIAVE, new Date().toISOString());
    } catch {
      // Navigazione privata: l'invito ricompare la prossima volta
    }
    evento.target.closest("[data-app-invito]").hidden = true;
  }
});
finestra.querySelector("[data-chiudi]").addEventListener("click", () => finestra.close());
aggiorna();
