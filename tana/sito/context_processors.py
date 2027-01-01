"""Menu del sito (D-30): le pagine di primo livello in menu; quelle con sottopagine diventano
un menu a tendina (es. Info)."""

from typing import Any

from django.http import HttpRequest
from wagtail.models import Site

from . import informativa


def menu(request: HttpRequest) -> dict[str, Any]:
    sito = Site.find_for_request(request)
    if sito is None:
        return {"menu_sito": [], "home_sito": None, "informativa_url": ""}
    home = sito.root_page
    voci = []
    for pagina in home.get_children().live().in_menu():
        figlie = list(pagina.get_children().live().in_menu())
        voci.append({"pagina": pagina, "figlie": figlie})
    return {"menu_sito": voci, "home_sito": home, "informativa_url": informativa.url()}
