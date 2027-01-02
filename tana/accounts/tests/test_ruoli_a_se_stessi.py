"""Un ruolo lo assegna sempre un'altra persona (D-39)."""

import pytest
from allauth.account.models import EmailAddress
from django.core.exceptions import ValidationError

from tana.accounts.models import Ruolo, User
from tana.accounts.services import allinea_ruoli_globali, nomina, nomina_per_email, ruoli_validi

from .test_ruolo_tecnico import accesso

pytestmark = pytest.mark.django_db
PAGINA = "/gestione/utenti/"
ERRORE = "Non puoi assegnare un ruolo a te stesso"


def entrato(client, *, gruppo=None, locale=None):
    utente = User.objects.create_user("capo@example.org")
    if gruppo:
        allinea_ruoli_globali(utente, [gruppo])
    if locale:
        nomina(utente, locale)
    client.force_login(utente)
    accesso(client, utente)
    return utente


@pytest.mark.parametrize(
    ("origine", "ruolo"),
    [
        ({"gruppo": "segreteria"}, Ruolo.AMMINISTRATORE),
        ({"gruppo": "segreteria"}, Ruolo.SEGRETERIA),
        ({"gruppo": "admin-multipiattaforma"}, Ruolo.PATTUGLIA),
        ({"locale": Ruolo.RESPONSABILE}, Ruolo.REDAZIONE),
    ],
)
@pytest.mark.parametrize("email", ["capo@example.org", "CAPO@Example.org", "altra@example.org"])
def test_mai_a_se_stessi(dati_iniziali, client, origine, ruolo, email):
    utente = entrato(client, **origine)
    EmailAddress.objects.create(user=utente, email="altra@example.org", verified=True)
    prima = ruoli_validi(utente)
    risposta = client.post(PAGINA, {"email": email, "ruolo": ruolo})
    assert risposta.status_code == 200 and ERRORE in risposta.content.decode()
    assert ruoli_validi(utente) == prima and User.objects.count() == 1


def test_agli_altri_si(dati_iniziali, client):
    entrato(client, gruppo="segreteria")
    dati = {"email": "nuova@example.org", "ruolo": Ruolo.AMMINISTRATORE}
    assert client.post(PAGINA, dati).status_code == 302
    assert ruoli_validi(User.objects.get(email="nuova@example.org")) == {Ruolo.AMMINISTRATORE}


def test_anche_nel_servizio_salvo_il_superutente(dati_iniziali):
    utente = User.objects.create_user("capo@example.org")
    with pytest.raises(ValidationError):
        nomina(utente, Ruolo.PATTUGLIA, assegnata_da=utente)
    assert not utente.nomine.exists()
    emergenza = User.objects.create_superuser("emergenza@example.org", "prova")
    assert nomina_per_email(emergenza.email, Ruolo.PATTUGLIA, assegnata_da=emergenza)[0].attiva
