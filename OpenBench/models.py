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

import hashlib
import json
import math
import os
import zstandard

from django.db.models import CharField, IntegerField, BigIntegerField, BooleanField, FloatField
from django.db.models import JSONField, ForeignKey, DateTimeField, OneToOneField, TextField
from django.db.models import CASCADE, PROTECT, SET_NULL, Model, TextChoices
from django.contrib.auth.models import User

from OpenSite.settings import MEDIA_ROOT

class Engine(Model):

    name     = CharField(max_length=128, db_index=True) # Earlier Workloads of a branch are found by it, see view_workload()
    source   = CharField(max_length=1024)
    sha      = CharField(max_length=64, db_index=True) # Earlier Benches are found by it, see known_bench()
    bench    = IntegerField(default=0)

    def __str__(self):
        return '{0} ({1})'.format(self.name, self.bench)

class Book(Model):

    # Workloads refer to Books by name, therefore the name is never changed
    name    = CharField(max_length=32, unique=True)
    source  = CharField(max_length=1024)
    sha     = CharField(max_length=64)
    enabled = BooleanField(default=True)

    def __str__(self):
        return self.name

class EngineConfig(Model):

    # Workloads refer to Engines by name, therefore the name is never changed
    name    = CharField(max_length=64, unique=True)
    private = BooleanField(default=False)
    nps     = IntegerField(default=0)
    source  = CharField(max_length=1024)
    enabled = BooleanField(default=True)

    # Space seperated lists, kept as strings for the sake of the edit forms
    build_path      = CharField(max_length=64, blank=True)
    build_compilers = CharField(max_length=64, blank=True)
    build_cpuflags  = CharField(max_length=64, blank=True)
    build_systems   = CharField(max_length=64, blank=True)

    # { 'test_presets' : {...}, 'tune_presets' : {...}, 'datagen_presets' : {...} }
    presets = JSONField(default=dict, blank=True)

    # May change the Engine's global presets, which are the ones with no owner
    owner = ForeignKey(User, SET_NULL, null=True, blank=True, related_name='owned_engines')

    def __str__(self):
        return self.name

    def build(self):
        return {
            'path'      : self.build_path,
            'compilers' : self.build_compilers.split(),
            'cpuflags'  : self.build_cpuflags.split(),
            'systems'   : self.build_systems.split(),
        }

    # Clients cache the build checksum, and restart when the Server's differs.
    # Refreshed here, so that it holds no matter who edited the EngineConfig

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        ServerState.refresh_build_checksum()

    def delete(self, *args, **kwargs):
        super().delete(*args, **kwargs)
        ServerState.refresh_build_checksum()

class ServerState(Model):

    # A single row, holding the values that change while the Server is running,
    # and must be seen by every process. Read on hot paths, so keep it small.
    build_checksum = CharField(max_length=64, default='')

    def __str__(self):
        return self.build_checksum

    @staticmethod
    def checksum():
        return ServerState.objects.values_list('build_checksum', flat=True).first() or ''

    @staticmethod
    def refresh_build_checksum():

        # Only the build settings are hashed, so that editing an nps value or a
        # preset does not needlessly send every Client off to restart itself.
        # Names are included, or two Engines built alike would cancel each other.

        checksum = hashlib.sha256(b'').digest()

        for config in EngineConfig.objects.all():
            serialized  = json.dumps([config.name, config.build()], sort_keys=True)
            partial_sum = hashlib.sha256(serialized.encode('utf-8')).digest()
            checksum    = bytes(a ^ b for a, b in zip(checksum, partial_sum))

        ServerState.objects.update_or_create(pk=1, defaults={ 'build_checksum' : checksum.hex() })

class Profile(Model):

    user      = ForeignKey(User, PROTECT, related_name='user')
    games     = BigIntegerField(default=0)
    tests     = IntegerField(default=0)
    repos     = JSONField(default=dict, blank=True, null=True)
    engine    = CharField(max_length=128, blank=True)
    enabled   = BooleanField(default=False)
    approver  = BooleanField(default=False)
    superuser = BooleanField(default=False)
    updated   = DateTimeField(auto_now=True)

    def __str__(self):
        return self.user.__str__()

class Machine(Model):

    user      = ForeignKey(User, PROTECT, related_name='owner')
    mnps      = FloatField(default=0.00)
    dev_mnps  = FloatField(default=0.00)
    base_mnps = FloatField(default=0.00)
    updated   = DateTimeField(auto_now=True, db_index=True)
    secret    = CharField(max_length=64, default='None')
    info      = JSONField()
    workload  = IntegerField(default=0)

    def __str__(self):
        return '[%d] %s' % (self.id, self.user.username)

class Result(Model):

    test     = ForeignKey('Test', PROTECT, related_name='test')
    machine  = ForeignKey('Machine', PROTECT, related_name='machine')
    updated  = DateTimeField(auto_now=True)

    # Trinomial Distributions
    losses = IntegerField(default=0)
    draws  = IntegerField(default=0)
    wins   = IntegerField(default=0)

    # Pentanomial Distributions
    LL = IntegerField(default=0)
    LD = IntegerField(default=0)
    DD = IntegerField(default=0)
    DW = IntegerField(default=0)
    WW = IntegerField(default=0)

    # Overall collection of Results
    games    = IntegerField(default=0)
    crashes  = IntegerField(default=0)
    timeloss = IntegerField(default=0)

    # Total counters for nodes and ms for NPS tracking
    dev_nodes         = BigIntegerField(default=0)
    dev_time          = BigIntegerField(default=0)
    dev_time_scaled   = BigIntegerField(default=0)
    base_nodes        = BigIntegerField(default=0)
    base_time         = BigIntegerField(default=0)
    base_time_scaled  = BigIntegerField(default=0)

    def __str__(self):
        return '{0} {1}'.format(self.test.dev.name, self.machine.__str__())

class Test(Model):

    class ScaleMethod(TextChoices):
        DEV  = 'DEV' , 'DEV'
        BASE = 'BASE', 'BASE'
        BOTH = 'BOTH', 'BOTH'

    # Misc information
    author      = CharField(max_length=64)
    upload_pgns = CharField(max_length=16, default='FALSE')
    info        = CharField(max_length=1024, default='', blank=True)

    # Discord messages about this Test, see OpenBench/workflows/notifications.py.
    # Tests of a Workflow stay 'off', since the Workflow announces them itself
    notify      = CharField(max_length=16, default='off')

    # Opening book settings
    book_name  = CharField(max_length=32)
    book_index = IntegerField(default=1)

    # Dev Engine, and all of its settings
    dev              = ForeignKey('Engine', PROTECT, related_name='dev')
    dev_repo         = CharField(max_length=1024)
    dev_engine       = CharField(max_length=64)
    dev_options      = CharField(max_length=2048)
    dev_network      = CharField(max_length=256, blank=True)
    dev_netname      = CharField(max_length=256, blank=True)
    dev_time_control = CharField(max_length=32)

    # Base Engine, and all of its settings
    base              = ForeignKey('Engine', PROTECT, related_name='base')
    base_repo         = CharField(max_length=1024)
    base_engine       = CharField(max_length=64)
    base_options      = CharField(max_length=2048)
    base_network      = CharField(max_length=256, blank=True)
    base_netname      = CharField(max_length=256, blank=True)
    base_time_control = CharField(max_length=32)

    # Changable Test Parameters
    workload_size = IntegerField(default=32)
    priority      = IntegerField(default=0)
    throughput    = IntegerField(default=0)

    # Scaling Mechanisms
    scale_method  = CharField(max_length=16, choices=ScaleMethod.choices, default=ScaleMethod.BASE)
    scale_nps     = IntegerField(default=0)

    # Regexes over the ISA and Microarch names that Clients report
    isa_regex   = CharField(max_length=128, default='.')
    uarch_regex = CharField(max_length=128, default='.')

    # Tablebases and Match runner adjudicatoins
    syzygy_wdl  = CharField(max_length=16, default='OPTIONAL')
    syzygy_adj  = CharField(max_length=16, default='OPTIONAL')
    win_adj     = CharField(max_length=64, default='movecount=3 score=400')
    draw_adj    = CharField(max_length=64, default='movenumber=40 movecount=8 score=10')

    # Test Mode specific values, either SPRT, GAMES, SPSA, or DATAGEN
    test_mode     = CharField(max_length=16, default='SPRT')
    elolower      = FloatField(default=0.0) # SPRT
    eloupper      = FloatField(default=0.0) # SPRT
    alpha         = FloatField(default=0.0) # SPRT
    beta          = FloatField(default=0.0) # SPRT
    lowerllr      = FloatField(default=0.0) # SPRT
    currentllr    = FloatField(default=0.0) # SPRT
    upperllr      = FloatField(default=0.0) # SPRT
    max_games     = IntegerField(default=0) # GAMES or DATAGEN
    genfens_args  = CharField(max_length=256, default='', blank=True) # DATAGEN
    play_reverses = BooleanField(default=False) # DATAGEN

    # Collection of all individual Result() objects
    games  = IntegerField(default=0) # Overall
    losses = IntegerField(default=0) # Trinomial
    draws  = IntegerField(default=0) # Trinomial
    wins   = IntegerField(default=0) # Trinomial
    LL     = IntegerField(default=0) # Pentanomial
    LD     = IntegerField(default=0) # Pentanomial
    DD     = IntegerField(default=0) # Pentanomial
    DW     = IntegerField(default=0) # Pentanomial
    WW     = IntegerField(default=0) # Pentanomial

    # Switching all future tests to Pentanomial
    use_tri   = BooleanField(default=False)
    use_penta = BooleanField(default=True)

    # All status flags associated with the test
    passed      = BooleanField(default=False)
    failed      = BooleanField(default=False)
    finished    = BooleanField(default=False)
    deleted     = BooleanField(default=False)
    approved    = BooleanField(default=False)
    error       = BooleanField(default=False)

    # Datetime house keeping for meta data
    creation    = DateTimeField(auto_now_add=True)
    updated     = DateTimeField(auto_now=True)

    # Exponentially decayed games and seconds, to estimate the recent throughput
    rate_games   = FloatField(default=0.0)
    rate_time    = FloatField(default=0.0)
    rate_updated = DateTimeField(null=True, blank=True)

    RATE_WINDOW     = 3600 # Time constant of the decay, in seconds
    RATE_MIN_WINDOW = 300  # Observed seconds required before reporting a rate

    # Errors that workers reported while playing, see OpenBench/error_watch.py. The baseline
    # holds the counts at the last restart, so that the limits apply to what happened since.
    crashes        = IntegerField(default=0)
    timelosses     = IntegerField(default=0)
    illegals       = IntegerField(default=0)
    error_baseline = JSONField(default=dict, blank=True)
    stop_reason    = CharField(max_length=256, default='', blank=True) # Why the Server stopped it

    # Warnings found when the Workload was created, see OpenBench/workloads/checks.py
    checks = JSONField(default=dict, blank=True)

    # Experiment journal: space separated tags, and free notes
    tags  = CharField(max_length=256, default='', blank=True)
    notes = TextField(default='', blank=True)

    def __str__(self):
        return '{0} vs {1} @ {2}'.format(self.dev.name, self.base.name, self.dev_time_control)

    def update_games_rate(self, games, now):

        # The first report only starts the clock, since its games were played over an unknown interval
        if self.rate_updated is None:
            self.rate_games = self.rate_time = 0.0

        else:
            decay = math.exp(-max(0.0, (now - self.rate_updated).total_seconds()) / self.RATE_WINDOW)
            self.rate_games = self.rate_games * decay + games
            self.rate_time  = self.rate_time  * decay + self.RATE_WINDOW * (1.0 - decay)

        self.rate_updated = now

    def games_per_minute(self, now):

        if self.rate_updated is None or self.rate_time < self.RATE_MIN_WINDOW:
            return None

        games, time = self.rate_games, self.rate_time

        # Running workloads decay towards zero while no results arrive. Finished ones stay frozen
        if not self.finished:
            decay = math.exp(-max(0.0, (now - self.rate_updated).total_seconds()) / self.RATE_WINDOW)
            games, time = games * decay, time * decay + self.RATE_WINDOW * (1.0 - decay)

        return 60.0 * games / time

    def results(self):
        return self.as_tri() if self.use_tri else self.as_penta()

    def as_tri(self):
        return (self.losses, self.draws, self.wins)

    def as_penta(self):
        return (self.LL, self.LD, self.DD, self.DW, self.WW)

    def as_nwld(self):
        return (self.games, self.wins, self.losses, self.draws)

    def workload_type_str(self):
        return {'SPSA' : 'tune', 'DATAGEN' : 'datagen'}.get(self.test_mode, 'test')

class LogEvent(Model):

    author     = CharField(max_length=128) # Username for the OpenBench Profile
    summary    = CharField(max_length=128) # Quick summary of the Event or Error
    log_file   = CharField(max_length=128) # .log file stored in /Media/

    machine_id = IntegerField(default=0)   # Only set for Client based Log Events
    test_id    = IntegerField(default=0, db_index=True) # Should always be set

    created    = DateTimeField(auto_now_add=True)

    def __str__(self):
        return "{0} {1} {2}".format(self.author, str(self.test_id), self.summary)

class Network(Model):

    default     = BooleanField(default=False)
    was_default = BooleanField(default=False)
    sha256      = CharField(max_length=8)
    name        = CharField(max_length=64)
    engine      = CharField(max_length=64)
    author      = CharField(max_length=64)
    created     = DateTimeField(auto_now_add=True)

    # True if we hold a zstd compressed copy of the file, at compressed_path()
    ob_compressed = BooleanField(default=False)

    # Names ending in these hold data that is already compressed
    COMPRESSED_SUFFIXES = (
        '.zst', '.zstd', '.gz', '.gzip', '.bz2', '.xz', '.lzma', '.zip', '.7z', '.lz4', '.br', '.z',
    )

    def __str__(self):
        return '[{}] {} ({})'.format(self.engine, self.name, self.sha256)

    def is_precompressed(self):
        return self.name.lower().endswith(self.COMPRESSED_SUFFIXES)

    def compressed_path(self):
        return os.path.join(MEDIA_ROOT, '%s.zst' % (self.sha256))

    def has_compressed_copy(self):
        # Trust the flag only if the file is actually there
        return self.ob_compressed and os.path.isfile(self.compressed_path())

    def build_compressed_copy(self):

        # Create Media/<sha256>.zst if appropriate. True if a usable copy exists
        source = os.path.join(MEDIA_ROOT, self.sha256)
        target = self.compressed_path()

        # Already compressed data gains nothing from being compressed again
        if self.is_precompressed():
            return False

        # Nothing to do if the copy exists already
        if os.path.isfile(target):
            return True

        # Nothing to compress if the original is missing
        if not os.path.isfile(source):
            return False

        # Write to a temp file first, so a partial copy is never left behind
        with open(source, 'rb') as fin, open(target + '.tmp', 'wb') as fout:
            zstandard.ZstdCompressor().copy_stream(fin, fout)
        os.replace(target + '.tmp', target)

        return True

class PGN(Model):

    test_id    = IntegerField(default=0)
    result_id  = IntegerField(default=0)
    book_index = IntegerField(default=0)
    processed  = BooleanField(default=False)

    def __str__(self):
        return self.filename()

    def filename(self):
        return '%s.%s.%s.pgn.bz2' % (self.test_id, self.result_id, self.book_index)

class SPSARun(Model):

    class SPSAReportingType(TextChoices):
        BULK    = 'BULK'   , 'BULK'
        BATCHED = 'BATCHED', 'BATCHED'

    class SPSADistributionType(TextChoices):
        SINGLE   = 'SINGLE'  , 'SINGLE'
        MULTIPLE = 'MULTIPLE', 'MULTIPLE'

    tune = OneToOneField(Test, on_delete=CASCADE, related_name='spsa_run', null=True, blank=True)

    reporting_type    = CharField(max_length=16, choices=SPSAReportingType.choices)
    distribution_type = CharField(max_length=16, choices=SPSADistributionType.choices)

    alpha      = FloatField() # Constants
    gamma      = FloatField()
    iterations = IntegerField()
    pairs_per  = IntegerField()
    a_ratio    = FloatField()

    # Convergence, see OpenBench/spsa_history.py. auto_stop is the largest drift of any
    # parameter, in units of its C_end, at which the tune counts as converged. 0 disables it.
    auto_stop     = FloatField(default=0.0)
    converged_at  = IntegerField(null=True, blank=True) # Games played when it stopped as converged
    last_snapshot = IntegerField(default=0)             # Games played at the latest SPSASnapshot

class SPSAParameter(Model):

    spsa_run  = ForeignKey(SPSARun, on_delete=CASCADE, related_name='parameters')
    name      = CharField(max_length=64)
    index     = IntegerField()
    value     = FloatField() # Only field that changes

    is_float  = BooleanField() # Constants
    start     = FloatField()
    min_value = FloatField()
    max_value = FloatField()
    c_end     = FloatField()
    r_end     = FloatField()

    c_value   = FloatField() # Constants pre-computed for speed
    a_value   = FloatField()

class SPSASnapshot(Model):

    # The values of every parameter, in the order of their index, every so many games
    spsa_run = ForeignKey(SPSARun, on_delete=CASCADE, related_name='snapshots')
    games    = IntegerField()
    values   = JSONField(default=list)

    class Meta:
        ordering = ['games']

class Workflow(Model):

    class Status(TextChoices):
        RUNNING   = 'RUNNING'  , 'RUNNING'   # Nodes are running, or about to be started
        ATTENTION = 'ATTENTION', 'ATTENTION' # At least one Node is STOPPED or ERROR
        PAUSED    = 'PAUSED'   , 'PAUSED'    # Manually paused, no new Nodes are started
        FINISHED  = 'FINISHED' , 'FINISHED'  # Every Node is FINISHED or SKIPPED
        ABORTED   = 'ABORTED'  , 'ABORTED'   # Manually aborted, nothing happens anymore

    author  = CharField(max_length=64)
    name    = CharField(max_length=128)
    status  = CharField(max_length=16, choices=Status.choices, default=Status.RUNNING, db_index=True)

    # Set for Workflows started from a Template, so that a newer push of the branch replaces them
    template = CharField(max_length=64, default='', blank=True)
    branch   = CharField(max_length=256, default='', blank=True)
    paused  = BooleanField(default=False)
    created = DateTimeField(auto_now_add=True)
    updated = DateTimeField(auto_now=True)

    # { 'defaults' : {...}, 'nodes' : { key : {...} }, 'edges' : [...] }, see OpenBench/workflows/graph.py
    graph = JSONField(default=dict)

    def __str__(self):
        return '[%d] %s' % (self.id, self.name)

    def is_final(self):
        return self.status in [Workflow.Status.FINISHED, Workflow.Status.ABORTED]

class WorkflowNode(Model):

    class State(TextChoices):
        WAITING  = 'WAITING' , 'WAITING'  # Not every incoming edge is decided yet
        RUNNING  = 'RUNNING' , 'RUNNING'  # The Test was created, and has no outcome yet
        FINISHED = 'FINISHED', 'FINISHED' # Decided, with the port in outcome
        SKIPPED  = 'SKIPPED' , 'SKIPPED'  # Can never start, since no incoming edge fired
        STOPPED  = 'STOPPED' , 'STOPPED'  # The Test was stopped or deleted by hand
        ERROR    = 'ERROR'   , 'ERROR'    # The Test could not be created

    workflow = ForeignKey(Workflow, CASCADE, related_name='nodes')
    key      = CharField(max_length=32)
    kind     = CharField(max_length=16)
    state    = CharField(max_length=16, choices=State.choices, default=State.WAITING)
    outcome  = CharField(max_length=16, blank=True) # Port that fired, once FINISHED
    test     = OneToOneField(Test, SET_NULL, null=True, blank=True, related_name='workflow_node')
    trigger  = CharField(max_length=32, blank=True) # Key of the Node whose edge started this one
    tuned    = CharField(max_length=2048, blank=True) # SPSA values, frozen when the Node finished
    detail   = CharField(max_length=256, blank=True)  # IF, the result its condition was evaluated on
    pinned   = JSONField(default=dict, blank=True)    # { side : sha } of engines given by a branch, see runner.pin_commits()
    held     = BooleanField(default=False)            # Its Test was stopped by pausing the Workflow, and resumes with it
    error    = CharField(max_length=1024, blank=True)
    started  = DateTimeField(null=True, blank=True)
    finished = DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [('workflow', 'key')]

    def __str__(self):
        return '[%d] %s %s' % (self.workflow_id, self.key, self.state)

class WorkflowTemplate(Model):

    # A Workflow graph that is started for a pushed branch, see OpenBench/automation.py.
    # '$branch' in the engines of its Nodes stands for the branch that was pushed.
    name    = CharField(max_length=64, unique=True) # As in the marker [ob:<name>] of a commit message
    author  = CharField(max_length=64)              # Workflows are created in this user's name
    graph   = JSONField(default=dict)
    enabled = BooleanField(default=True)
    created = DateTimeField(auto_now_add=True)
    updated = DateTimeField(auto_now=True)

    def __str__(self):
        return self.name

class PushEvent(Model):

    # A push that Github announced, processed by the WorkflowWatcher, see OpenBench/automation.py
    delivery  = CharField(max_length=64, unique=True) # X-GitHub-Delivery, so that a redelivery is ignored
    repo      = CharField(max_length=1024)
    branch    = CharField(max_length=256)
    sha       = CharField(max_length=64)
    message   = TextField(default='', blank=True)
    processed = BooleanField(default=False, db_index=True)
    result    = CharField(max_length=1024, default='', blank=True)
    created   = DateTimeField(auto_now_add=True)

    def __str__(self):
        return '%s@%s' % (self.branch, self.sha[:8])

class Ladder(Model):

    # Measures each new commit of a branch against one fixed anchor commit, see OpenBench/ladder.py
    name         = CharField(max_length=128)
    author       = CharField(max_length=64)
    engine       = CharField(max_length=64)
    repo         = CharField(max_length=1024)
    branch       = CharField(max_length=128, default='main')
    anchor_sha   = CharField(max_length=64)
    anchor_bench = IntegerField()
    anchor_label = CharField(max_length=256, default='', blank=True)
    settings     = JSONField(default=dict, blank=True) # Fields of the Test form, see ladder.build_post()
    enabled      = BooleanField(default=True)
    poll_hours   = IntegerField(default=6) # Github is asked for new commits this often, besides pushes
    last_polled  = DateTimeField(null=True, blank=True)
    created      = DateTimeField(auto_now_add=True)

    def __str__(self):
        return '[%d] %s' % (self.id, self.name)

class LadderPoint(Model):

    ladder    = ForeignKey(Ladder, CASCADE, related_name='points')
    sha       = CharField(max_length=64)
    anchor    = CharField(max_length=64, default='', blank=True)  # The anchor it was measured against
    label     = CharField(max_length=256, default='', blank=True) # First line of the commit message
    test      = ForeignKey(Test, SET_NULL, null=True, blank=True, related_name='ladder_points')
    error     = CharField(max_length=1024, default='', blank=True) # Why no Test could be created
    created   = DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return '[%d] %s' % (self.ladder_id, self.sha[:8])
