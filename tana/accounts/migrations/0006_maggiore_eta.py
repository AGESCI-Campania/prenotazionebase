"""Maggiore età (D-34): gli account già presenti sono considerati maggiorenni (decisione di Andrea
dell'1/1/2027), distinti da chi lo dichiara nella richiesta o nella registrazione."""

from django.db import migrations, models
from django.utils import timezone


def considera_maggiorenni(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    User.objects.using(schema_editor.connection.alias).filter(maggiore_eta="").update(
        maggiore_eta="CONSIDERATA", maggiore_eta_il=timezone.now()
    )


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0005_inviti_sestante"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="maggiore_eta",
            field=models.CharField(
                blank=True,
                choices=[
                    ("DICHIARATA", "dichiarata dalla persona"),
                    ("CONSIDERATA", "considerata tale all'aggiornamento"),
                ],
                max_length=12,
                verbose_name="maggiore età",
            ),
        ),
        migrations.AddField(
            model_name="user",
            name="maggiore_eta_il",
            field=models.DateTimeField(blank=True, null=True, verbose_name="maggiore età dal"),
        ),
        migrations.RunPython(considera_maggiorenni, migrations.RunPython.noop),
    ]
