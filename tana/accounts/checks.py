from typing import Any

from django.conf import settings
from django.core.checks import Warning as Avviso
from django.core.checks import register

from . import ruoli_timone


@register()
def token_di_timone(app_configs: Any, **kwargs: Any) -> list[Avviso]:
    """Un token corto lascia spento il servizio: meglio dirlo."""
    if settings.TIMONE_RUOLI_TOKEN and not ruoli_timone.attivo():
        return [
            Avviso(
                "TIMONE_RUOLI_TOKEN è troppo corto: i ruoli per Timone restano spenti.",
                hint="Generarne uno con: openssl rand -hex 32",
                id="tana.W001",
            )
        ]
    return []
