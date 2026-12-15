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

# Estimates of how long Workloads will still run.
#
#   >>> remaining_games(test)        # Games still to play, or None if there is no telling
#   >>> remaining_seconds(test, now) # The same at the recent throughput, see Test.games_per_minute()
#
# An SPRT's LLR grows about linearly with the games, as long as the results keep their
# distribution. So the LLR per game so far tells how many games it takes to reach the bound
# it heads for. Early on, or while the LLR stays close to 0, that is too noisy to say.
#
# Workloads that have not started yet, like the waiting Nodes of a Workflow, are estimated
# from history instead, see typical_seconds(): the median games of recent finished SPRTs at
# the same time control, at the median throughput those had.

import math
import statistics

MIN_GAMES = 400  # Before which an SPRT's estimate is too noisy
MIN_LLR   = 0.15 # Below which the direction of an SPRT is anyone's guess
MAX_RATIO = 50   # Estimates beyond this many times the games so far are no estimates
MIN_RATE  = 0.1  # Games per minute, below which a Workload stands still, and has no end in sight
HISTORY   = 30   # Finished Workloads looked at for typical_seconds()

def remaining_games(test, target=None):

    # target replaces the planned games of a tune, as for a Workflow Node that is done earlier
    if test.finished:
        return 0

    if test.test_mode == 'SPRT':

        if test.games < MIN_GAMES or abs(test.currentllr) < MIN_LLR:
            return None

        target = test.upperllr if test.currentllr > 0 else test.lowerllr
        games  = test.games * (target / test.currentllr - 1.0)
        return int(games) if 0 <= games <= MAX_RATIO * test.games else None

    if test.test_mode in ['GAMES', 'DATAGEN']:
        return max(0, test.max_games - test.games)

    if test.test_mode == 'SPSA':
        run = test.spsa_run
        return max(0, int(target if target is not None else 2 * run.pairs_per * run.iterations) - test.games)

    return None

def remaining_seconds(test, now, target=None):

    games = remaining_games(test, target)
    rate  = test.games_per_minute(now)

    if games is None or not rate or rate < MIN_RATE:
        return None

    return 60.0 * games / rate

def describe(seconds):

    # '~2h 10m', '~45m', '~3d 4h'
    if seconds is None:
        return '-'

    minutes = int(round(seconds / 60.0))
    if minutes < 1:
        return '<1m'

    if minutes < 60:
        return '~%dm' % (minutes)

    hours = minutes // 60
    if hours < 48:
        return '~%dh %02dm' % (hours, minutes % 60)

    return '~%dd %dh' % (hours // 24, hours % 24)

def typical_seconds(mode, time_control, games=None):

    # How long a Workload of this mode and time control takes, from recent ones, or None.
    # games, if given, replaces the typical number of games, as for SPSA tunes, whose length is known.
    from django.db.models import Q
    from django.utils import timezone
    from OpenBench.models import Test

    now      = timezone.now()
    finished = Test.objects.filter(finished=True, deleted=False, dev_time_control=time_control, rate_updated__isnull=False)
    rates    = [rate for test in finished.order_by('-id')[:HISTORY] if (rate := test.games_per_minute(now))]

    if not rates:
        return None

    if games is None:
        decided = finished.filter(Q(passed=True) | Q(failed=True), test_mode=mode)
        played  = list(decided.order_by('-id').values_list('games', flat=True)[:HISTORY])
        if not played:
            return None
        games = statistics.median(played)

    return 60.0 * games / statistics.median(rates)

# # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # #
#                     PROBABILITY THAT A RUNNING SPRT PASSES                    #
# # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # #

# In the normalized Elo model of PentanomialSPRT() (stats.py), a game pair with the score x
# adds about (t1 - t0) * (x - 0.5) / sigma - (t1^2 - t0^2) / 2 to the LLR, where t0 and t1 are
# the bounds as normalized t-values, and sigma the spread of the pair scores. With the true
# t-value t, the LLR therefore walks with the drift (t1 - t0) * (t - (t0 + t1) / 2) and the
# variance (t1 - t0)^2 per pair. A walk with drift m and variance v, now at the LLR x between
# the bounds a < x < b, reaches b first with the probability
#
#     (1 - exp(-2 m (x - a) / v)) / (1 - exp(-2 m (b - a) / v)),      or (x - a) / (b - a) for m = 0
#
# The true t is unknown. After N pairs, the measured one is about normal around it, with a
# standard deviation of 1 / sqrt(N). Early on, that alone allows far more Elo than patches
# ever have, and the probabilities come out far too sure. So it is combined with a prior of how
# strong patches are: normal, with the mean and spread of the Elo of earlier SPRTs, after taking
# out their own noise, see elo_prior(). The probability is averaged over the resulting posterior.
# Simulated SPRTs with OpenBench's own LLR confirm that the probabilities are calibrated.
# Trinomial SPRTs, which use BayesElo, get no probability.

MIN_PAIRS   = 100        # Before which the spread of the scores is too uncertain
GRID_STEPS  = 121        # Points of the average over the true t-value, within 6 standard deviations
PRIOR       = (0.0, 3.0) # Mean and spread of the Elo of patches, while there is too little history
PRIOR_MIN   = 1.0        # Smallest spread, so that a quiet history never makes it overconfident
PRIOR_TESTS = 200        # Finished SPRTs that the prior is taken from
PRIOR_TTL   = 600        # Seconds the prior is kept, since it changes slowly

_prior_cache = { 'time' : 0.0, 'value' : None }

def elo_prior():

    # (mean, spread) of the true Elo of recent SPRTs: the spread of their measured Elo, less
    # the part that their own noise explains. Cached, since every running SPRT on a page needs it.
    import time
    from django.db.models import Q
    from OpenBench.models import Test
    from OpenBench.stats import Elo

    if _prior_cache['value'] and time.time() - _prior_cache['time'] < PRIOR_TTL:
        return _prior_cache['value']

    # Only SPRTs that were decided: stopped ones, by hand, for errors, or by a newer push, measured
    # too little. One broken engine of -1000 Elo must not swamp the spread either, so values far
    # from the median, by its absolute deviation, are left out.
    decided = Test.objects.filter(Q(passed=True) | Q(failed=True), test_mode='SPRT', deleted=False, games__gte=2 * MIN_PAIRS)
    results = []
    for test in decided.order_by('-id')[:PRIOR_TESTS]:
        lower, elo, upper = Elo(test.results())
        results.append((elo, ((upper - lower) / 3.92) ** 2)) # The 95% interval spans 3.92 standard deviations

    if results:
        median    = statistics.median(elo for elo, var in results)
        deviation = statistics.median(abs(elo - median) for elo, var in results) * 1.4826
        results   = [(elo, var) for elo, var in results if abs(elo - median) <= max(5 * deviation, 2 * PRIOR_MIN)]

    measured = [elo for elo, var in results]
    noise    = [var for elo, var in results]

    value = PRIOR
    if len(measured) >= 20:
        mean   = sum(measured) / len(measured)
        spread = sum((elo - mean) ** 2 for elo in measured) / (len(measured) - 1) - sum(noise) / len(noise)
        value  = (mean, max(PRIOR_MIN, math.sqrt(max(spread, 0.0))))

    _prior_cache.update(time=time.time(), value=value)
    return value

def elo_to_t(elo, sigma):
    # The normalized t-value of an Elo difference, for scores that spread by sigma
    return (1.0 / (1.0 + 10.0 ** (-elo / 400.0)) - 0.5) / sigma

def hit_upper(x, a, b, drift, variance):

    # Probability that the walk reaches b before a
    if abs(drift) < 1e-12:
        return (x - a) / (b - a)

    k = -2.0 * drift / variance
    try:
        return (1.0 - math.exp(k * (x - a))) / (1.0 - math.exp(k * (b - a)))
    except OverflowError: # A drift that strong decides it either way
        return 1.0 if drift > 0 else 0.0

def sprt_posterior(test, prior=None, sigma=None):

    # What the LLR walk of a running pentanomial SPRT depends on, as a dict, or None:
    #   sigma         Spread of the pair scores, the measured one, or the given one before MIN_PAIRS
    #   x, a, b       The LLR, and its bounds
    #   t0, t1        The bounds as normalized t-values, exactly as PentanomialSPRT() computes them
    #   grid          [(weight, t)], the posterior of the true t-value, from the results and the prior
    if test.test_mode != 'SPRT' or test.finished or not test.use_penta:
        return None

    counts, scores, scale = test.as_penta(), [0.0, 0.25, 0.5, 0.75, 1.0], math.sqrt(2)

    n        = sum(counts)
    mean     = sum(score * count for score, count in zip(scores, counts)) / n if n else 0.5
    variance = sum((score - mean) ** 2 * count for score, count in zip(scores, counts)) / n if n else 0.0

    # Too few pairs to tell their spread, or none at all, for want of a given one
    if n < MIN_PAIRS or variance <= 0:
        if sigma is None:
            return None
        variance = sigma ** 2

    nelo_per_t = 800 / math.log(10)
    t0, t1     = (elo / nelo_per_t * scale for elo in (test.elolower, test.eloupper))

    sigma = math.sqrt(variance)
    t_hat = (mean - 0.5) / sigma
    a, b  = test.lowerllr, test.upperllr

    # The posterior of the true t-value: the measured one, with the prior of patches
    prior_elo, prior_spread = prior or elo_prior()
    prior_t   = elo_to_t(prior_elo, sigma)
    prior_var = ((elo_to_t(prior_elo + prior_spread, sigma) - elo_to_t(prior_elo - prior_spread, sigma)) / 2) ** 2
    post_var  = 1.0 / (n + 1.0 / prior_var)
    post_mean = post_var * (n * t_hat + prior_t / prior_var)

    # Points of a normal distribution, within 6 standard deviations
    grid = []
    for step in range(GRID_STEPS):
        z = -6.0 + 12.0 * step / (GRID_STEPS - 1)
        grid.append((math.exp(-0.5 * z * z), post_mean + z * math.sqrt(post_var)))

    return { 'sigma' : sigma, 'x' : min(max(test.currentllr, a), b), 'a' : a, 'b' : b, 't0' : t0, 't1' : t1, 'grid' : grid }

def pass_probability(test, prior=None):

    # Probability that a running SPRT passes, or None if there is no telling yet.
    # prior is (mean, spread) of the Elo of patches, by default from elo_prior()
    if test.test_mode != 'SPRT':
        return None

    if test.finished:
        return 1.0 if test.passed else 0.0 if test.failed else None

    # Trinomial SPRTs measure BayesElo with a fitted draw Elo, which this model does not describe
    if not (walk := sprt_posterior(test, prior)):
        return None

    x, a, b, t0, t1 = walk['x'], walk['a'], walk['b'], walk['t0'], walk['t1']
    width = (t1 - t0) ** 2

    # Average over the true t-value
    total = weight_sum = 0.0
    for weight, t in walk['grid']:
        total += weight * hit_upper(x, a, b, (t1 - t0) * (t - (t0 + t1) / 2), width)
        weight_sum += weight

    return min(1.0, max(0.0, total / weight_sum))

def describe_probability(probability):
    return '-' if probability is None else '%d%%' % (round(100 * probability))

# # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # #
#                   WHICH RUNNING SPRT A MACHINE SHOULD PLAY                    #
# # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # #

# Machines that play the SPRTs one after the other, instead of side by side, get results
# sooner: a Test that is played alone finishes in a fraction of the time. Which one goes first
# is a scheduling problem. Ordering jobs by their value per remaining work maximizes the value
# delivered over time (Smith's rule), so an SPRT is ranked by
#
#     (E[normalized Elo, if it passes] + RESULT_VALUE) / E[seconds it still takes]
#
# both averaged over the posterior of sprt_posterior(). The Elo of a patch counts only once it
# passes, and counts against it if a loss would pass. Every result, a pass or a fail, is also
# worth RESULT_VALUE: without it, an SPRT on its way to fail would have no value, and wait
# behind every new one, while its author waits for the verdict. The remaining pairs follow from
# the same walk as hit_upper(): with drift m and variance v, from x between a < x < b, a walk
# that ends at b with probability p takes (p (b - x) + (1 - p) (a - x)) / m pairs, or
# (x - a) (b - x) / v for m = 0. A Machine that has not built a Test's engines yet first spends
# COMPILE_SECONDS on each, which a Test it already plays need not.
#
# Simulations of the queue of Fispur in September and October 2026, with bounds [0, 3] and a
# confidence of 0.05, at the full and half capacity: without RESULT_VALUE, gainers merged after
# 12-81 hours and failures took 75-1894 hours. With 1 nElo, gainers merged after 13-118 hours,
# and failures took 37-503. Taking the shortest SPRT first (a large RESULT_VALUE) brought the
# failures to 33-366 hours, but doubled the time to merge when the machines are shared. Taking
# the largest |LLR| first is the same as taking the oldest one first: a running SPRT always
# beats a new one at 0, and gainers then merged after 33-745 hours.

SIGMA_DEFAULT   = 0.18  # Spread of the pair scores of an SPRT that has too few of its own yet
COMPILE_SECONDS = 45    # Seconds a Machine spends to build an engine it has not built recently
GAME_MOVES      = 60    # Moves a side makes in a typical game, for the increments
UNKNOWN_SECONDS = 30.0  # Seconds a side of a game takes with nodes or depth, which tell no time
RESULT_VALUE    = 1.0   # Normalized Elo that any result of an SPRT is worth, see above

def side_seconds(time_control):

    # About how long a side of a game takes with this time control, by the clock it may use
    from OpenBench.utils import TimeControl

    kind = TimeControl.control_type(time_control)

    if kind == TimeControl.FIXED_TIME:
        return GAME_MOVES * float(time_control.split('=')[1]) / 1000.0

    if kind in (TimeControl.FISCHER, TimeControl.CYCLIC):
        moves, _, clock = time_control.rpartition('/')
        base, _, inc    = clock.partition('+')
        periods         = GAME_MOVES / int(moves) if moves else 1.0
        return float(base or 0) * periods + float(inc or 0) * GAME_MOVES

    return UNKNOWN_SECONDS

def game_seconds(test):
    return side_seconds(test.dev_time_control) + side_seconds(test.base_time_control)

def sprt_outlook(test, prior=None):

    # (Normalized Elo expected from the SPRT passing, pairs it is expected to still take), or None
    if not (walk := sprt_posterior(test, prior, SIGMA_DEFAULT)):
        return None

    x, a, b, t0, t1 = (walk[key] for key in ('x', 'a', 'b', 't0', 't1'))
    width    = (t1 - t0) ** 2
    nelo_per = 800 / math.log(10) / math.sqrt(2) # Normalized Elo of a t-value, as in sprt_posterior()

    gain = pairs = weight_sum = 0.0
    for weight, t in walk['grid']:

        drift  = (t1 - t0) * (t - (t0 + t1) / 2)
        passes = hit_upper(x, a, b, drift, width)

        if abs(drift) * (b - a) < 1e-6 * width:
            left = (x - a) * (b - x) / width
        else:
            left = (passes * (b - x) + (1.0 - passes) * (a - x)) / drift

        gain       += weight * t * nelo_per * passes
        pairs      += weight * max(left, 0.0)
        weight_sum += weight

    return gain / weight_sum, pairs / weight_sum

def sprt_rank(test, prior=None, unbuilt=0):

    # Value per second of the SPRT, see above, for a Machine that still has to build this many of its engines
    if not (outlook := sprt_outlook(test, prior)):
        return None

    gain, pairs = outlook
    seconds     = max(pairs, 1.0) * 2 * game_seconds(test)
    rank        = (gain + RESULT_VALUE) / seconds

    # The building delays the Workload the Machine plays, about 2 * workload_size games a thread
    if unbuilt:
        workload = 2 * test.workload_size * game_seconds(test)
        delay    = unbuilt * COMPILE_SECONDS
        rank    *= workload / (workload + delay) if rank > 0 else (workload + delay) / workload

    return rank
