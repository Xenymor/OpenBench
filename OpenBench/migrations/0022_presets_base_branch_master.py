# Upstream sets the base_branch of every test and datagen preset to master here.
# This fork keeps the presets as 0020_wipe_engine_presets converted them, since
# its engines name their main branch differently, like Fispur's 'main'. The file
# stays, so that later upstream migrations still find it.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('OpenBench', '0021_engineconfig_owner'),
    ]

    operations = []
