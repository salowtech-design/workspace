from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tasks', '0006_delete_batch'),
    ]

    operations = [
        migrations.AddField(model_name='taskcomment', name='edited_at', field=models.DateTimeField(blank=True, null=True)),
    ]
