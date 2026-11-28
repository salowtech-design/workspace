from django.db import migrations, models


class Migration(migrations.Migration):
    """Stop generating a location for new profiles. Existing rows are not touched: whether a stored value was chosen by the person
    cannot be told from the row, so the profile page labels the old default value instead of erasing or trusting it."""

    dependencies = [
        ('directory', '0005_seed_reporting_lock'),
    ]

    operations = [
        migrations.AlterField(model_name='employeeprofile', name='location', field=models.CharField(blank=True, default='', max_length=128)),
    ]
