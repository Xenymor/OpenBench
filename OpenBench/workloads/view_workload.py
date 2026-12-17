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
# >>> view_workload(request, workload, type)
#
# A Workload can be a "TEST", which is an SPRT, or FIXED type
# A Workload can be a "TUNE", which is an SPSA tuning session
# A Workload can be a "DATAGEN", which is a Data Generation session

import datetime

from collections import defaultdict

from django.db.models import BooleanField, ExpressionWrapper, F, Q
from django.utils import timezone

import OpenBench.error_watch
import OpenBench.eta
import OpenBench.views
import OpenBench.stats
from OpenBench.models import *
from OpenBench.workloads.checks import describe as describe_checks
from OpenBench.workloads.modify_workload import bench_corrections

def view_workload(request, workload, workload_type):

    assert workload_type in [ 'TEST', 'TUNE', 'DATAGEN' ]

    # The individual per-machine Result rows are never sent with the page; they
    # are fetched on demand via the "Fetch Individual Results" button. The
    # aggregate summary is fetched automatically once the page loads.

    data = {
        'workload' : workload,
    }

    # Tests created by, or attached to, a Workflow link back to it
    if node := WorkflowNode.objects.select_related('workflow').filter(test=workload).first():
        data['workflow_node']  = node
        data['workflow_label'] = node.workflow.graph['nodes'].get(node.key, {}).get('label') or node.key

        # Its Workflow has moved on, so (re)starting the Test changes nothing there
        if node.state in [WorkflowNode.State.FINISHED, WorkflowNode.State.SKIPPED] and not (workload.passed or workload.failed):
            data['workflow_hint'] = ('%s of Workflow #%d is decided already (%s), so the Workflow ignores this Test from now on. '
                'Restarting it only spends games.' % (data['workflow_label'], node.workflow.id, node.outcome or node.state.lower()))

        elif node.held:
            data['workflow_hint'] = 'Paused with Workflow #%d. Resume the Workflow to continue it.' % (node.workflow.id)

    # Workers stopped the Workload for a wrong Bench, which it can be restarted with
    data['bench_corrections'] = bench_corrections(workload)

    # Warnings from its creation, and errors while playing, see checks.py and error_watch.py
    data['warnings'] = describe_checks(workload.checks or {})
    if workload.crashes or workload.timelosses or workload.illegals:
        data['errors'] = OpenBench.error_watch.summary({ 'crashes' : workload.crashes, 'timelosses' : workload.timelosses, 'illegals' : workload.illegals })

    # How long it still runs, see OpenBench/eta.py
    if not workload.finished:
        data['eta'] = OpenBench.eta.describe(OpenBench.eta.remaining_seconds(workload, timezone.now()))
        if (chance := OpenBench.eta.pass_probability(workload)) is not None:
            data['pass_chance'] = OpenBench.eta.describe_probability(chance)

    # Earlier Workloads of the same branch, so that an idea is not tried twice unknowingly
    data['related'] = (Test.objects.filter(dev__name=workload.dev.name, dev_engine=workload.dev_engine, deleted=False)
                       .exclude(id=workload.id).select_related('dev', 'base').order_by('-id')[:10])

    # Ladders that this Workload belongs to
    data['ladder_point'] = workload.ladder_points.select_related('ladder').first()

    if workload_type == 'TEST':
        data['type']= workload_type
        data['dev_text'] = 'Dev'

    if workload_type == 'TUNE':
        data['type'] = workload_type
        data['dev_text'] = ''

    if workload_type == 'DATAGEN':
        data['type'] = workload_type
        data['dev_text'] = 'Dev'

    return OpenBench.views.render(request, 'workload.html', data)

def fetch_results(workload):

    # One minute prior to now
    target = datetime.datetime.utcnow()
    target = target.replace(tzinfo=timezone.utc)
    target = target - datetime.timedelta(minutes=1)

    # Create `active` field for current machines
    qs = Result.objects.filter(test=workload).select_related('machine__user').annotate(
        active=ExpressionWrapper(
            Q(machine__updated__gte=target) &
            Q(test_id=F('machine__workload')),
            output_field=BooleanField()
        )
    )

    # Drop Results that have played nothing and are no longer active
    qs = qs.filter(Q(games__gt=0) | Q(active=True))

    # Hand back the raw pentanomial buckets; the individual results table is
    # formatted client-side in OpenBench/static/workload_utils.js
    qs = qs.values(
        'machine__id',
        'machine__user__username',
        'games',
        'LL', 'LD', 'DD', 'DW', 'WW',
        'timeloss',
        'crashes',
        'active',
    )

    return list(qs)

def fetch_result_summaries(workload):

    # Aggregate the pentanomial counters across every Result of the workload,
    # grouped three ways: by the User who ran it, and by the reporting Machine's
    # cpu_name, isa_name and uarch_name. We only ever sum penta; the trinomial counts and
    # crash/timeloss/active fields are intentionally left out.
    qs = Result.objects.filter(test=workload).select_related('machine__user')
    qs = qs.values(
        'machine__user__username',
        'machine__info',
        'LL', 'LD', 'DD', 'DW', 'WW',
        'dev_nodes',
        'dev_time',
        'dev_time_scaled',
        'base_nodes',
        'base_time',
        'base_time_scaled',
    )

    by_user  = defaultdict(lambda: [0, 0, 0, 0, 0])
    by_cpu   = defaultdict(lambda: [0, 0, 0, 0, 0])
    by_isa   = defaultdict(lambda: [0, 0, 0, 0, 0])
    by_uarch = defaultdict(lambda: [0, 0, 0, 0, 0])

    nps_user  = defaultdict(lambda: [0, 0, 0, 0, 0, 0])
    nps_cpu   = defaultdict(lambda: [0, 0, 0, 0, 0, 0])
    nps_isa   = defaultdict(lambda: [0, 0, 0, 0, 0, 0])
    nps_uarch = defaultdict(lambda: [0, 0, 0, 0, 0, 0])

    def accumulate(bucket, key, values):
        total = bucket[key if key else 'Unknown']
        for i in range(len(values)):
            total[i] += values[i]

    for row in qs:
        user  = row['machine__user__username']
        info  = row['machine__info'] or {}
        cpu   = info.get('cpu_name')
        isa   = info.get('isa_name')
        uarch = info.get('uarch_name')

        penta = (row['LL'], row['LD'], row['DD'], row['DW'], row['WW'])

        accumulate(by_user, user, penta);
        accumulate(by_cpu,  cpu,  penta);
        accumulate(by_isa,  isa,  penta);
        accumulate(by_uarch, uarch, penta);

        nodes = (
            row['dev_nodes'], row['dev_time'], row['dev_time_scaled'],
            row['base_nodes'], row['base_time'], row['base_time_scaled']
        )

        accumulate(nps_user, user, nodes)
        accumulate(nps_cpu,  cpu,  nodes)
        accumulate(nps_isa,  isa,  nodes)
        accumulate(nps_uarch, uarch, nodes)

    # Turn a { key: penta } bucket into ready-to-display rows: the penta as a
    # single "(a, b, c, d, e)" string, a point-estimate Elo with its symmetric
    # error bar, the pair count, and the share of the grouping's total. Largest
    # contributor comes first.

    def elo_display(penta):
        lower, mu, upper = OpenBench.stats.Elo(penta)
        return '%.2f ± %.2f' % (mu, (upper - lower) / 2)

    def summarize(bucket, nps_stats):
        def compute_nps(nodes, time_ms):
            return round((1000 * nodes) / time_ms) if nodes else 0

        total_pairs = sum(sum(penta) for penta in bucket.values())
        rows = [{
            'key'             : key,
            'penta'           : '(%d, %d, %d, %d, %d)' % tuple(penta),
            'elo'             : elo_display(penta),
            'pairs'           : sum(penta),
            'percent'         : '%.2f' % (100.0 * sum(penta) / total_pairs if total_pairs else 0.0),
            'dev_nps'         : compute_nps(nps_stats[key][0], nps_stats[key][1]),
            'dev_nps_scaled'  : compute_nps(nps_stats[key][0], nps_stats[key][2]),
            'base_nps'        : compute_nps(nps_stats[key][3], nps_stats[key][4]),
            'base_nps_scaled' : compute_nps(nps_stats[key][3], nps_stats[key][5]),
            'dev_nodes'       : nps_stats[key][0],
            'dev_time'        : nps_stats[key][1],
            'base_nodes'      : nps_stats[key][3],
            'base_time'       : nps_stats[key][4],
        } for key, penta in bucket.items()]
        return sorted(rows, key=lambda row: row['pairs'], reverse=True)

    return {
        'user'       : summarize(by_user, nps_user),
        'cpu_name'   : summarize(by_cpu,  nps_cpu),
        'isa_name'   : summarize(by_isa,  nps_isa),
        'uarch_name' : summarize(by_uarch, nps_uarch),
    }
