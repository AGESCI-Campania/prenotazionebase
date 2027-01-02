from django.http import HttpRequest

from tana.accounts import permessi


def menu(request: HttpRequest) -> dict[str, str | None]:
    """Voce «Gestione» nel menu per chi ha un ruolo che la vede (§6): la pagina che apre."""
    return {"menu_gestione": permessi.pagina_gestione(permessi.con_ruoli_sestante(request.user))}
