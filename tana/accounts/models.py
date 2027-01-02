"""Utente di Tana: si identifica con l'email (richiedenti e account di gestione via Sestante).

AUTH_USER_MODEL = "accounts.User": non modificabile dopo la prima migrazione.
I ruoli di gestione sono nomine (§6, P-12): ogni ruolo è anche un gruppo Django con lo stesso
nome, così i permessi (es. le notifiche di gestione) si assegnano ai ruoli dall'admin. Le nomine
`da_sso` sono i ruoli globali di Sestante, ricalcolati a ogni login SSO (D-28).
"""

import datetime
from typing import Any, ClassVar

from django.conf import settings
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.utils import timezone


class UserManager(BaseUserManager["User"]):
    use_in_migrations = True

    def _create_user(self, email: str, password: str | None, **extra: Any) -> User:
        if not email:
            raise ValueError("L'email è obbligatoria.")
        user = self.model(email=self.normalize_email(email), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email: str, password: str | None = None, **extra: Any) -> User:
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra)

    def create_superuser(self, email: str, password: str | None = None, **extra: Any) -> User:
        extra["is_staff"] = True
        extra["is_superuser"] = True
        return self._create_user(email, password, **extra)


class MaggioreEta(models.TextChoices):
    """Da che cosa risulta (D-34): la dichiarazione della persona non si confonde con gli account
    già presenti all'introduzione della casella."""

    DICHIARATA = "DICHIARATA", "dichiarata dalla persona"
    CONSIDERATA = "CONSIDERATA", "considerata tale all'aggiornamento"


class User(AbstractUser):
    username = None  # type: ignore[assignment]
    email = models.EmailField("email", unique=True)
    # Immagine del profilo dell'editor arrivata da Sestante (tana.accounts.avatar): nome del file
    # salvato e impronta del contenuto, per riconoscerla e riscriverla solo quando cambia
    avatar_sestante = models.CharField(max_length=255, blank=True, editable=False)
    avatar_sestante_sha256 = models.CharField(max_length=64, blank=True, editable=False)
    maggiore_eta = models.CharField(
        "maggiore età", max_length=12, choices=MaggioreEta.choices, blank=True
    )
    maggiore_eta_il = models.DateTimeField("maggiore età dal", null=True, blank=True)
    # Email «il tuo account sta per essere cancellato» (D-36): vuoto se non è in scadenza
    avviso_cancellazione_il = models.DateTimeField(
        "avviso di cancellazione del", null=True, blank=True, editable=False
    )

    # Spento da `RuoliSestanteMiddleware` nella sessione con una lettura dei gruppi troppo vecchia
    ruoli_sestante_in_sessione = True

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    objects: ClassVar[UserManager] = UserManager()  # type: ignore[assignment]

    class Meta:
        verbose_name = "utente"
        verbose_name_plural = "utenti"

    def __str__(self) -> str:
        return self.email


class Ruolo(models.TextChoices):
    PATTUGLIA = "PATTUGLIA", "Pattuglia"
    AMMINISTRATORE = "AMMINISTRATORE", "Amministratore"
    RESPONSABILE = "RESPONSABILE", "Responsabile della base"
    REDAZIONE = "REDAZIONE", "Redazione"
    SEGRETERIA = "SEGRETERIA", "Segreteria regionale"
    TECNICO = "TECNICO", "Tecnico"  # solo da Sestante, apre solo gli Aggiornamenti (D-37)


# Senza una nuova lettura dei gruppi da Sestante un ruolo globale è sospeso (D-38)
DURATA_RUOLI_SESTANTE = datetime.timedelta(days=30)


class NominaQuerySet(models.QuerySet["Nomina"]):
    def valide(self) -> NominaQuerySet:
        """Le nomine che danno i permessi adesso: unica regola per permessi e Timone (D-35).
        Senza i ruoli globali sospesi; quanto valgono in una sessione lo dice `sessione.py`."""
        return self.filter(
            models.Q(da_sso=False)
            | models.Q(confermata_il__gt=timezone.now() - DURATA_RUOLI_SESTANTE),
            attiva=True,
        )


class Nomina(models.Model):
    """Ruolo di gestione di un utente. Più persone possono avere lo stesso ruolo (diarchia)."""

    utente = models.ForeignKey(User, on_delete=models.CASCADE, related_name="nomine")
    ruolo = models.CharField(max_length=20, choices=Ruolo.choices)
    da_sso = models.BooleanField(
        "da Sestante", default=False, help_text="Ruolo globale dal claim groups di Sestante."
    )
    attiva = models.BooleanField(default=True)
    confermata_il = models.DateTimeField(
        "confermata da Sestante il", null=True, blank=True, editable=False
    )
    assegnata_da = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    assegnata_il = models.DateTimeField(auto_now_add=True)
    aggiornata_il = models.DateTimeField(auto_now=True)

    objects = NominaQuerySet.as_manager()

    class Meta:
        verbose_name = "nomina"
        verbose_name_plural = "nomine"
        ordering = ("utente", "ruolo")
        constraints = (
            # Una sola nomina attiva per ruolo e origine (locale o Sestante)
            models.UniqueConstraint(
                fields=("utente", "ruolo", "da_sso"),
                condition=models.Q(attiva=True),
                name="nomina_attiva_unica",
            ),
            # Il ruolo tecnico arriva solo da Sestante, per qualunque strada (D-37)
            models.CheckConstraint(
                condition=~models.Q(ruolo="TECNICO") | models.Q(da_sso=True),
                name="nomina_tecnico_solo_da_sestante",
            ),
        )

    def __str__(self) -> str:
        origine = " (Sestante)" if self.da_sso else ""
        return f"{self.utente}: {self.get_ruolo_display()}{origine}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        nuova = self._state.adding
        if nuova and self.da_sso and self.confermata_il is None:
            self.confermata_il = timezone.now()
        super().save(*args, **kwargs)
        if nuova:
            # Un avviso di cancellazione già partito non vale più, anche se il ruolo poi finisce
            User.objects.filter(pk=self.utente_id).update(avviso_cancellazione_il=None)

    @property
    def sospesa(self) -> bool:
        """Ruolo globale non riletto da Sestante da troppo tempo (D-38)."""
        return self.da_sso and (
            self.confermata_il is None
            or self.confermata_il <= timezone.now() - DURATA_RUOLI_SESTANTE
        )


class InvitoSestante(models.Model):
    """Invito su Sestante per un account pre-registrato (P-12, contratto SSO § 10).

    `uuid` è il pk dell'invito su Sestante: serve per il link, per rimandarlo e per revocarlo.
    Il record sparisce al primo login Sestante dell'utente.
    """

    utente = models.OneToOneField(User, on_delete=models.CASCADE, related_name="invito_sestante")
    uuid = models.UUIDField("invito su Sestante", unique=True)
    scade_il = models.DateTimeField()
    inviato_da = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    inviato_il = models.DateTimeField()

    class Meta:
        verbose_name = "invito su Sestante"
        verbose_name_plural = "inviti su Sestante"

    def __str__(self) -> str:
        return f"Invito di {self.utente}"
