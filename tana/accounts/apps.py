from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "tana.accounts"
    label = "accounts"
    verbose_name = "Account"

    def ready(self) -> None:
        from . import checks  # noqa: F401
