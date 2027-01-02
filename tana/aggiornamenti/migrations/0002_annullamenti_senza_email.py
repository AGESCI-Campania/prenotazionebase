from django.db import migrations


def togli_email(apps, schema_editor):
    """Il messaggio degli annullamenti conteneva l'email di chi li aveva fatti."""
    richieste = apps.get_model("aggiornamenti", "RichiestaAggiornamento")
    richieste.objects.filter(stato="ANNULLATO", messaggio__startswith="Annullato da ").update(
        messaggio="Richiesta annullata."
    )


class Migration(migrations.Migration):
    dependencies = [("aggiornamenti", "0001_initial")]

    operations = [migrations.RunPython(togli_email, migrations.RunPython.noop)]
