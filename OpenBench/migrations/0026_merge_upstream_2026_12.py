# Joins this fork's migrations with those of upstream's merge in December 2026.
# Both numbered theirs 0017 to 0023 on their own, under different names.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('OpenBench', '0023_profile_superuser_from_user'),
        ('OpenBench', '0025_workflow_pause_and_templates'),
    ]

    operations = []
