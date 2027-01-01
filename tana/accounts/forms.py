"""Registrazione con email e password: form di allauth più la maggiore età (D-34)."""

from typing import Any

from allauth.account.forms import SignupForm
from django import forms
from django.http import HttpRequest

from tana.sito.informativa import testo_con_link

from .services import dichiara_maggiore_eta

ETICHETTA_MAGGIORE_ETA = "Dichiaro di essere maggiorenne"


class RegistrazioneForm(SignupForm):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["maggiorenne"] = forms.BooleanField(
            label=ETICHETTA_MAGGIORE_ETA,
            required=True,
            help_text=testo_con_link("Leggi l'{link}.", "informativa sul trattamento dei dati"),
        )

    def custom_signup(self, request: HttpRequest, user: Any) -> None:
        super().custom_signup(request, user)
        dichiara_maggiore_eta(user)
