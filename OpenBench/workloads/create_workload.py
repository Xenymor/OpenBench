# # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # #
#                                                                             #
#   OpenBench is a chess engine testing framework authored by Andrew Grant.   #
#   <https://github.com/AndyGrant/OpenBench>           <andrew@grantnet.us>   #
#                                                                             #
#   OpenBench is free software: you can redistribute it and/or modify         #
#   it under the terms of the GNU General Public License as published by      #
#   the Free Software Foundation, either version 3 of the License, or         #
#   (at your option) any later version.                                       #
#                                                                             #
#   OpenBench is distributed in the hope that it will be useful,              #
#   but WITHOUT ANY WARRANTY; without even the implied warranty of            #
#   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the             #
#   GNU General Public License for more details.                              #
#                                                                             #
#   You should have received a copy of the GNU General Public License         #
#   along with this program.  If not, see <http://www.gnu.org/licenses/>.     #
#                                                                             #
# # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # #

# Module serves a singular purpose, to invoke:
# >>> create_workload(request, type)
#
# A Workload can be a "TEST", which is an SPRT, or FIXED type.
# A Workload can be a "TUNE", which is an SPSA tuning session.
# A Workload can be a "DATAGEN", which is a FIXED length datagen.
#
# This module will either create the workload and return the user to the index,
# which will display their newly created test. Or it will return them to index,
# with a list of errors that need to be fixed. Warnings may also be displayed,
# see OpenBench/workloads/checks.py, for example if the Base appears ahead of the Dev.

import math

from django.db import transaction

import OpenBench.model_utils
import OpenBench.presets
import OpenBench.spsa_utils
import OpenBench.utils
import OpenBench.views

import Client.isa_detector
import Client.uarch_detector

from OpenBench.config import OPENBENCH_CONFIG
from OpenBench.models import *
from OpenBench.workflows import notifications
from OpenBench.workloads.checks import run_checks, describe as describe_checks
from OpenBench.workloads.verify_workload import verify_workload, determine_info

def create_workload(request, workload_type):

    assert workload_type in [ 'TEST', 'TUNE', 'DATAGEN' ]

    if not request.user.is_authenticated:
        return OpenBench.views.redirect(request, '/login/', error='Only enabled users can create tests')

    if not Profile.objects.get(user=request.user).enabled:
        return OpenBench.views.redirect(request, '/login/', error='Only enabled users can create tests')

    if request.method == 'GET':

        engines    = EngineConfig.objects.filter(enabled=True).order_by('name')
        is_manager = OpenBench.views.has_manage_permissions(request)

        data = {
            'networks' : list(Network.objects.all().values()),
            'books'    : Book.objects.filter(enabled=True).order_by('name'),
            'engines'  : engines,

            # Every ISA and Microarch a Client can report, for the regex selectors
            'isa_names'   : Client.isa_detector.ISA_NAMES,
            'uarch_names' : Client.uarch_detector.UARCH_NAMES,

            # The presets, nps and source are all applied by create_workload.js
            'engine_configs' : {
                engine.name : {
                    **OpenBench.model_utils.engine_config_to_dict(engine, request.user.id),
                    'can_edit_global' : OpenBench.presets.can_edit_global(engine, request.user, is_manager),
                }
                for engine in engines
            },

            # What was sent before the Workload was refused, filled back in by create_workload.js
            'restore_form' : restored_form(request, workload_type),
        }

        if workload_type == 'TEST':
            data['workload']        = workload_type
            data['dev_text']        = 'Dev'
            data['dev_title_text']  = 'Dev'
            data['submit_text']     = 'Create Engine Test'
            data['submit_endpoint'] = '/test/new/'

        if workload_type == 'TUNE':
            data['workload']        = workload_type
            data['dev_text']        = ''
            data['dev_title_text']  = 'Engine'
            data['submit_text']     = 'Create SPSA Tune'
            data['submit_endpoint'] = '/tune/new/'

        if workload_type == 'DATAGEN':
            data['workload']        = workload_type
            data['dev_text']        = 'Dev'
            data['dev_title_text']  = 'Dev'
            data['submit_text']     = 'Create Datagen'
            data['submit_endpoint'] = '/datagen/new/'

        return OpenBench.views.render(request, 'create_workload.html', data)

    if workload_type == 'TEST':
        workload, errors = create_new_test(request)

    elif workload_type == 'TUNE':
        workload, errors = create_new_tune(request)

    elif workload_type == 'DATAGEN':
        workload, errors = create_new_datagen(request)

    if errors != [] and errors != None:
        paths = { 'TEST' : '/test/new/', 'TUNE' : '/tune/new/', 'DATAGEN' : '/datagen/new/' }
        remember_form(request, workload_type)
        return OpenBench.views.redirect(request, paths[workload_type], error='\n'.join(errors))

    finalize_workload(workload, request.user)

    # Warnings like a Dev that is behind its Base, which the Workload's page keeps showing
    warning = '\n'.join(describe_checks(workload.checks)) or None

    return OpenBench.views.redirect(request, '/index/', warning=warning)

FORM_SESSION_KEY = 'workload_form'

def remember_form(request, workload_type):

    # A refused Workload sends the user back to the form, which would otherwise start over
    fields = { key : value for key, value in request.POST.items() if key not in ('csrfmiddlewaretoken', 'submit') }
    request.session[FORM_SESSION_KEY] = { 'type' : workload_type, 'fields' : fields }

def restored_form(request, workload_type):

    # Only once, and only for the same kind of form, so a later visit starts with the presets again
    saved = request.session.pop(FORM_SESSION_KEY, None)
    return saved['fields'] if saved and saved.get('type') == workload_type else None

def finalize_workload(workload, user, check_base=False):

    # Shared with Workflows, which create their Tests without a web request
    profile = Profile.objects.get(user=user)
    summary = 'CREATE P=%d TP=%d' % (workload.priority, workload.throughput)
    LogEvent.objects.create(author=user.username, summary=summary, log_file='', test_id=workload.id)

    if not OPENBENCH_CONFIG['use_cross_approval'] and profile.approver:
        workload.approved = True; workload.save()

    # Warnings about the engines, see OpenBench/workloads/checks.py
    if workload.test_mode in ['SPRT', 'GAMES']:
        workload.checks = run_checks(workload, check_base)
        workload.save(update_fields=['checks'])

def apply_sprt_bounds(test, bounds):

    # Replaces the SPRT bounds of a Test that has not started, for example with non-regression
    # bounds once its Dev turns out to have the same Bench as its Base. The confidence stays.
    sprt = parse_sprt_fields(bounds, '[%r, %r]' % (test.beta, test.alpha))
    test.elolower, test.eloupper = sprt['elolower'], sprt['eloupper']

def create_new_test(request):

    # Collects erros, and collects all data from the Github API
    errors, (dev_info, base_info) = verify_workload(request, 'TEST')

    if errors:
        return None, errors

    test                   = Test()
    test.author            = request.user.username
    test.book_name         = request.POST['book_name']
    test.upload_pgns       = request.POST['upload_pgns']
    test.info              = determine_info(request, dev_info[4])

    test.dev               = Engine.objects.create(name=dev_info[1], source=dev_info[0], sha=dev_info[2], bench=dev_info[3])
    test.dev_repo          = request.POST['dev_repo']
    test.dev_engine        = request.POST['dev_engine']
    test.dev_options       = request.POST['dev_options']
    test.dev_network       = request.POST['dev_network']
    test.dev_time_control  = OpenBench.utils.TimeControl.parse(request.POST['dev_time_control'])

    test.base              = Engine.objects.create(name=base_info[1], source=base_info[0], sha=base_info[2], bench=base_info[3])
    test.base_repo         = request.POST['base_repo']
    test.base_engine       = request.POST['base_engine']
    test.base_options      = request.POST['base_options']
    test.base_network      = request.POST['base_network']
    test.base_time_control = OpenBench.utils.TimeControl.parse(request.POST['base_time_control'])

    test.workload_size     = int(request.POST['workload_size'])
    test.priority          = int(request.POST['priority'])
    test.throughput        = int(request.POST['throughput'])

    test.syzygy_wdl        = request.POST['syzygy_wdl']
    test.syzygy_adj        = request.POST['syzygy_adj']
    test.win_adj           = request.POST['win_adj']
    test.draw_adj          = request.POST['draw_adj']

    test.scale_method      = request.POST['scale_method']
    test.scale_nps         = int(request.POST['scale_nps'])

    test.isa_regex         = request.POST['isa_regex']
    test.uarch_regex       = request.POST['uarch_regex']

    test.test_mode         = request.POST['test_mode']
    test.notify            = notifications.test_level(request.POST.get('notify')) # Workflows send 'off'

    if test.test_mode == 'SPRT':
        sprt          = parse_sprt_fields(request.POST['test_bounds'], request.POST['test_confidence'])
        test.elolower = sprt['elolower']
        test.eloupper = sprt['eloupper']
        test.alpha    = sprt['alpha']
        test.beta     = sprt['beta']
        test.lowerllr = math.log(test.beta / (1.0 - test.alpha))
        test.upperllr = math.log((1.0 - test.beta) / test.alpha)

    if test.test_mode == 'GAMES':
        test.max_games = int(request.POST['test_max_games'])

    if test.dev_network:
        test.dev_netname = Network.objects.get(engine=test.dev_engine, sha256=test.dev_network).name

    if test.base_network:
        test.base_netname = Network.objects.get(engine=test.base_engine, sha256=test.base_network).name

    test.save()

    profile = Profile.objects.get(user=request.user)
    profile.tests += 1
    profile.save()

    return test, None

def create_new_tune(request):

    # Collects erros, and collects all data from the Github API
    errors, dev_info = verify_workload(request, 'TUNE')

    if errors:
        return None, errors

    test                  = Test()
    test.author           = request.user.username
    test.book_name        = request.POST['book_name']
    test.upload_pgns      = request.POST['upload_pgns']
    test.info             = request.POST['info']

    test.dev              = test.base              = Engine.objects.create(name=dev_info[1], source=dev_info[0], sha=dev_info[2], bench=dev_info[3])
    test.dev_repo         = test.base_repo         = request.POST['dev_repo']
    test.dev_engine       = test.base_engine       = request.POST['dev_engine']
    test.dev_options      = test.base_options      = request.POST['dev_options']
    test.dev_network      = test.base_network      = request.POST['dev_network']
    test.dev_time_control = test.base_time_control = OpenBench.utils.TimeControl.parse(request.POST['dev_time_control'])

    test.workload_size    = int(request.POST['spsa_pairs_per'])
    test.priority         = int(request.POST['priority'])
    test.throughput       = int(request.POST['throughput'])

    test.syzygy_wdl       = request.POST['syzygy_wdl']
    test.syzygy_adj       = request.POST['syzygy_adj']
    test.win_adj          = request.POST['win_adj']
    test.draw_adj         = request.POST['draw_adj']

    test.scale_method     = request.POST['scale_method']
    test.scale_nps        = int(request.POST['scale_nps'])

    test.isa_regex        = request.POST['isa_regex']
    test.uarch_regex      = request.POST['uarch_regex']

    test.test_mode        = 'SPSA'
    test.notify           = notifications.test_level(request.POST.get('notify')) # Workflows send 'off'

    if test.dev_network:
        name = Network.objects.get(engine=test.dev_engine, sha256=test.dev_network).name
        test.dev_netname = test.base_netname = name

    with transaction.atomic():
        test.save()
        OpenBench.spsa_utils.create_spsa_run(test, request).save()

    profile = Profile.objects.get(user=request.user)
    profile.tests += 1
    profile.save()

    return test, None

def parse_sprt_fields(bounds, confidence):

    # Both formatted as [float1, float2]: Bounds are [elolower, eloupper], Confidence is [beta, alpha]
    elolower, eloupper = map(float, bounds.strip('[]').split(','))
    beta, alpha        = map(float, confidence.strip('[]').split(','))

    return { 'elolower' : elolower, 'eloupper' : eloupper, 'alpha' : alpha, 'beta' : beta }

def create_new_datagen(request):

    # Collects erros, and collects all data from the Github API
    errors, (dev_info, base_info) = verify_workload(request, 'DATAGEN')

    if errors:
        return None, errors

    test                   = Test()
    test.author            = request.user.username
    test.book_name         = request.POST['book_name']
    test.upload_pgns       = request.POST['upload_pgns']
    test.info              = request.POST['info']

    test.dev               = Engine.objects.create(name=dev_info[1], source=dev_info[0], sha=dev_info[2], bench=dev_info[3])
    test.dev_repo          = request.POST['dev_repo']
    test.dev_engine        = request.POST['dev_engine']
    test.dev_options       = request.POST['dev_options']
    test.dev_network       = request.POST['dev_network']
    test.dev_time_control  = OpenBench.utils.TimeControl.parse(request.POST['dev_time_control'])

    test.base              = Engine.objects.create(name=base_info[1], source=base_info[0], sha=base_info[2], bench=base_info[3])
    test.base_repo         = request.POST['base_repo']
    test.base_engine       = request.POST['base_engine']
    test.base_options      = request.POST['base_options']
    test.base_network      = request.POST['base_network']
    test.base_time_control = OpenBench.utils.TimeControl.parse(request.POST['base_time_control'])

    test.max_games         = int(request.POST['datagen_max_games'])
    test.genfens_args      = request.POST['datagen_custom_genfens']
    test.play_reverses     = request.POST['datagen_play_reverses'] == 'YES'

    test.workload_size     = int(request.POST['workload_size'])
    test.priority          = int(request.POST['priority'])
    test.throughput        = int(request.POST['throughput'])

    test.syzygy_wdl        = request.POST['syzygy_wdl']
    test.syzygy_adj        = request.POST['syzygy_adj']
    test.win_adj           = request.POST['win_adj']
    test.draw_adj          = request.POST['draw_adj']

    test.scale_method      = request.POST['scale_method']
    test.scale_nps         = int(request.POST['scale_nps'])

    test.isa_regex         = request.POST['isa_regex']
    test.uarch_regex       = request.POST['uarch_regex']

    test.test_mode         = 'DATAGEN'

    test.use_tri           = not test.play_reverses
    test.use_penta         = test.play_reverses

    if test.dev_network:
        test.dev_netname = Network.objects.get(engine=test.dev_engine, sha256=test.dev_network).name

    if test.base_network:
        test.base_netname = Network.objects.get(engine=test.base_engine, sha256=test.base_network).name

    test.save()

    profile = Profile.objects.get(user=request.user)
    profile.tests += 1
    profile.save()

    return test, None
