# Presets used to be hand written json. They are now saved from the workload
# creation page, so their format changed:
#
#   Before: a 'default' preset, which the form applied first, and named presets
#           holding only what differs from it. 'both_' keys set the Dev and the Base.
#   Now:    every preset holds all of its values, and the form opens with the first.
#
# Upstream wipes every preset here. This fork converts them instead, keeping the
# file's name so that later upstream migrations still find it:
#
#   - Each preset takes the values of 'default', with its own on top
#   - 'both_' keys become the 'dev_' and 'base_' keys, which win over them
#   - Keys a preset can no longer hold, like Benches and Networks, are dropped
#   - Presets left empty, like an empty 'default', are dropped
#   - The presets are global, 'default' first, then the others in their old order
#
# A group whose presets already carry an 'index' is in the new format, and is kept.

from django.db import migrations

PRESET_TYPES = [ 'test_presets', 'tune_presets', 'datagen_presets' ]

# The keys of OpenBench/presets.py at the time of this migration

COMMON_PRESET_KEYS = [
    'dev_branch', 'dev_options', 'dev_time_control',
    'book_name', 'upload_pgns', 'priority', 'throughput', 'syzygy_wdl',
    'syzygy_adj', 'win_adj', 'draw_adj',
    'isa_regex', 'uarch_regex', 'scale_method',
]

BASE_PRESET_KEYS = [ 'base_branch', 'base_options', 'base_time_control', 'workload_size' ]

PRESET_KEYS = {
    'test_presets'    : COMMON_PRESET_KEYS + BASE_PRESET_KEYS + [
        'test_bounds', 'test_confidence', 'test_max_games' ],
    'tune_presets'    : COMMON_PRESET_KEYS + [
        'spsa_reporting_type', 'spsa_distribution_type', 'spsa_alpha', 'spsa_gamma',
        'spsa_A_ratio', 'spsa_iterations', 'spsa_pairs_per', 'spsa_auto_stop' ],
    'datagen_presets' : COMMON_PRESET_KEYS + BASE_PRESET_KEYS + [
        'datagen_custom_genfens', 'datagen_play_reverses', 'datagen_max_games' ],
}


def expand(settings, sides):

    # 'both_' keys first, so that the keys of a single side win over them
    values = {}

    for key, value in settings.items():
        if key.startswith('both_'):
            for side in sides:
                values[side + key[len('both'):]] = value

    for key, value in settings.items():
        if not key.startswith('both_'):
            values[key] = value

    return values


def convert_group(preset_type, group):

    if not isinstance(group, dict):
        return {}

    if any(isinstance(x, dict) and 'index' in x for x in group.values()):
        return group

    sides   = [ 'dev' ] if preset_type == 'tune_presets' else [ 'dev', 'base' ]
    default = group.get('default') if isinstance(group.get('default'), dict) else {}
    names   = ([ 'default' ] if 'default' in group else []) + [ x for x in group if x != 'default' ]

    converted = {}

    for name in names:

        if not isinstance(group[name], dict):
            continue

        values = { **expand(default, sides), **expand(group[name], sides) }
        values = { k : str(v) for k, v in values.items() if k in PRESET_KEYS[preset_type] and v is not None }

        if values:
            converted[name] = { **values, 'index' : len(converted) }

    return converted


def convert_presets(apps, schema_editor):

    EngineConfig = apps.get_model('OpenBench', 'EngineConfig')

    for config in EngineConfig.objects.all():
        presets = config.presets if isinstance(config.presets, dict) else {}
        config.presets = { x : convert_group(x, presets.get(x, {})) for x in PRESET_TYPES }
        config.save(update_fields=['presets'])


class Migration(migrations.Migration):

    dependencies = [
        ('OpenBench', '0019_test_isa_uarch_regex'),
    ]

    operations = [
        # The old format is not restored on reverse
        migrations.RunPython(convert_presets, migrations.RunPython.noop),
    ]
