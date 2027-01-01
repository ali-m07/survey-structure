"""Bounded, stateless study design and analysis for analyst-supplied batches.

Designs are versioned by method and canonical input. Respondents use opaque keys.
Do not use these outputs in production until independently validated per method.
"""
import hashlib
import json
import math
import random
from collections import Counter
from itertools import combinations, product

from rest_framework.exceptions import ValidationError


def check(condition, message):
    if not condition:
        raise ValidationError({'study': message})


def sequence(values, low, high):
    check(isinstance(values, list) and low <= len(values) <= high,
          f'Expected an array of length {low}–{high}.')
    return values


def labels(values, low=2, high=32):
    sequence(values, low, high)
    check(all(type(v) is str and v.strip() and len(v) <= 100 for v in values)
          and len(set(values)) == len(values), 'Expected distinct nonblank labels.')
    return values


def integer(value, low, high):
    check(type(value) is int and low <= value <= high, f'Expected an integer from {low} to {high}.')
    return value


def price(value):
    check(type(value) in (int, float) and 0 < value <= 10**12, 'Invalid positive price.')
    return value


def concept(design, data, rng):
    concepts = labels(design.get('concepts'))[:]
    mode = design.get('mode')
    check(mode in ('single', 'sequential'), 'Select single or sequential.')
    keys = labels(data.get('subjects'), 1, 2000)
    rng.shuffle(concepts)
    # A randomly permuted Latin square. Preserve the roster order across retries.
    order = list(range(len(concepts)))
    assignments = []
    for index, key in enumerate(keys):
        if index % len(concepts) == 0:
            rng.shuffle(order)
        start = order[index % len(concepts)]
        row = concepts[start:] + concepts[:start]
        assignments.append({'subject': key, 'order': row[:1] if mode == 'single' else row})
    return {'assignments': assignments, 'assumptions': 'Fixed ordered roster. Balanced positions per complete block.'}


def gabor(design, data, rng):
    prices = [price(p) for p in sequence(design.get('prices'), 2, 64)]
    check(prices == sorted(set(prices)), 'Prices must be strictly increasing.')
    counts = Counter()
    pending = []
    for answers in sequence(data.get('answers'), 1, 5000):
        lo, hi = 0, len(prices)
        for answer in sequence(answers, 0, len(prices)):
            check(type(answer) is bool and lo < hi, 'Expected yes/no answers until the threshold is determined.')
            mid = (lo + hi) // 2
            if answer:
                lo = mid + 1
            else:
                hi = mid
        if lo != hi:
            pending.append({'row': len(pending) + counts.total(), 'next': prices[(lo + hi) // 2]})
        else:
            counts[lo] += 1
    n = counts.total()
    curve = []
    for index, p in enumerate(prices):
        if n:
            demand = sum(v for k, v in counts.items() if k > index) / n
            curve.append({'price': p, 'demand': demand, 'revenue': demand * p})
    return {'curve': curve, 'pending': pending, 'completed': n,
            'assumptions': 'Binary staircase, monotone acceptance. Revenue per completed respondent.'}


def crossing(curve, a, b):
    previous = None
    for row in curve:
        d = row[a] - row[b]
        if d == 0:
            return row['price']
        if previous and previous[1] * d < 0:
            p, delta = previous
            return p + (row['price'] - p) * delta / (delta - d)
        previous = row['price'], d
    return None


def westendorp(design, data, rng):
    rows = sequence(data.get('prices'), 1, 5000)
    columns = [Counter() for _ in range(4)]
    for row in rows:
        values = [price(p) for p in sequence(row, 4, 4)]
        check(values == sorted(set(values)), 'Require too cheap < cheap < expensive < too expensive.')
        for counts, p in zip(columns, values):
            counts[p] += 1
    n = len(rows)
    running = [n, n, 0, 0]
    curve = []
    names = ['too_cheap', 'cheap', 'expensive', 'too_expensive']
    for p in sorted(set().union(*columns)):
        for i in (2, 3):
            running[i] += columns[i][p]
        curve.append({'price': p, **{k: v / n for k, v in zip(names, running)}})
        for i in (0, 1):
            running[i] -= columns[i][p]
    pairs = {'optimal': (0, 3), 'indifference': (1, 2), 'lower': (0, 2), 'upper': (1, 3)}
    return {'curve': curve, 'intersections': {
        key: crossing(curve, names[i], names[j]) for key, (i, j) in pairs.items()
    }, 'assumptions': 'Inclusive empirical tails. First linear crossing, null if absent.'}


def maxdiff(design, data, rng):
    items = labels(design.get('items'), 3, 32)
    k = integer(design.get('size'), 2, min(8, len(items) - 1))
    check(math.comb(len(items), k) <= 300, 'Too many blocks for exact balance.')
    blocks = list(map(list, combinations(items, k)))
    rng.shuffle(blocks)
    for block in blocks:
        rng.shuffle(block)
    shown, scores, pairs = Counter(), Counter(), Counter()
    for row in sequence(data.get('answers', []), 0, 10000):
        check(isinstance(row, dict), 'Invalid choice.')
        block = blocks[integer(row.get('block'), 0, len(blocks) - 1)]
        best, worst = row.get('best'), row.get('worst')
        check(best in block and worst in block and best != worst, 'Select two distinct displayed items.')
        shown.update(block)
        pairs.update(combinations(sorted(block), 2))
        scores[best] += 1
        scores[worst] -= 1
    return {'blocks': blocks, 'planned_per_item': math.comb(len(items)-1, k-1),
            'planned_per_pair': math.comb(len(items)-2, k-2),
            'pair_exposures': [[a, b, pairs[a, b]] for a, b in combinations(sorted(items), 2)],
            'items': [{'item': item, 'shown': shown[item],
                       'score': scores[item] / shown[item] if shown[item] else None} for item in items],
            'assumptions': 'Complete block design. Descriptive (best minus worst) / actual exposures.'}



def inverse(matrix):
    """Gauss-Jordan on the positive definite posterior precision."""
    n = len(matrix)
    rows = [row[:] + [float(i == j) for j in range(n)] for i, row in enumerate(matrix)]
    for i in range(n):
        rows[i] = [v / rows[i][i] for v in rows[i]]
        for j in range(n):
            if j != i:
                rows[j] = [v - rows[j][i]*w for v, w in zip(rows[j], rows[i])]
    return [row[n:] for row in rows]


def probability(beta, x):
    return 1 / (1 + math.exp(-sum(b*v for b, v in zip(beta, x))))


def fit(train):
    # Paired choice, first level reference coding, independent N(0,1) priors.
    n = len(train[0][0])
    beta = [0.] * n
    for _ in range(25):
        gradient = [-b for b in beta]
        precision = [[float(i == j) for j in range(n)] for i in range(n)]
        for x, y in train:
            p = probability(beta, x)
            for i, xi in enumerate(x):
                gradient[i] += xi * (y - p)
                for j, xj in enumerate(x):
                    precision[i][j] += xi*xj*p*(1-p)
        covariance = inverse(precision)
        delta = [sum(v*g for v, g in zip(row, gradient)) for row in covariance]
        if max(map(abs, delta)) < 1e-7:
            return beta, [math.sqrt(covariance[i][i]) for i in range(n)]
        beta = [b + max(-1, min(1, d)) for b, d in zip(beta, delta)]
    raise ValidationError({'study': 'Choice model failed to converge.'})


def conjoint(design, data, rng):
    attrs = design.get('attributes')
    check(isinstance(attrs, dict), 'Attributes must map names to level lists.')
    keys = labels(sorted(attrs), 2, 6)
    levels = [labels(attrs[key], 2, 6) for key in keys]
    check(math.prod(map(len, levels)) <= 100, 'Limit design to 100 profiles.')
    banned = sequence(design.get('exclude', []), 0, 50)
    for rule in banned:
        check(isinstance(rule, dict) and rule and all(k in attrs and v in attrs[k] for k, v in rule.items()),
              'Invalid prohibited combination.')
    profiles = []
    for values in product(*levels):
        profile = dict(zip(keys, values))
        if not any(all(profile[k] == v for k, v in rule.items()) for rule in banned):
            profiles.append(profile)
    check(all(any(p[k] == v for p in profiles) for k in keys for v in attrs[k]),
          'A level has no feasible profile.')
    pairs = list(combinations(profiles, 2))
    size = integer(design.get('tasks'), 2, min(100, len(pairs)))
    holdout = integer(design.get('holdout'), 1, size - 1)
    rng.shuffle(pairs)
    tasks = [{'profiles': rng.sample(pair, 2), 'holdout': i >= size - holdout}
             for i, pair in enumerate(pairs[:size])]
    result = {'tasks': tasks, 'assumptions': 'Paired conditional logit, first level baseline, independent '
              'choices and standard normal priors. Approximate 95% marginal Laplace intervals.'}
    terms = [(k, v) for k in keys for v in attrs[k][1:]]
    train, test = [], []
    for answer in sequence(data.get('answers', []), 0, 1000):
        check(isinstance(answer, dict), 'Invalid choice.')
        task = tasks[integer(answer.get('task'), 0, size-1)]
        left, right = task['profiles']
        x = [(right[k] == v) - (left[k] == v) for k, v in terms]
        target = test if task['holdout'] else train
        target.append((x, integer(answer.get('choice'), 0, 1)))
    if train or test:
        check(train and test, 'Supply both training and holdout choices.')
        beta, sd = fit(train)
        result['effects'] = [{'attribute': k, 'level': v, 'estimate': b, 'interval': [b-1.96*s, b+1.96*s]}
                             for (k, v), b, s in zip(terms, beta, sd)]
        result['holdout_brier'] = sum((probability(beta, x) - y)**2 for x, y in test) / len(test)
    return result


METHODS = {'concept': concept, 'gabor': gabor, 'westendorp': westendorp,
           'maxdiff': maxdiff, 'conjoint': conjoint}


def evaluate(method, data, survey_id):
    check(method in METHODS and isinstance(data, dict), 'Expected study method and JSON object.')
    design = data.get('design', {})
    check(isinstance(design, dict), 'Expected a design object.')
    canonical = json.dumps([1, method, survey_id, design], sort_keys=True)
    version = hashlib.sha256(canonical.encode()).hexdigest()
    if data.get('answers') and method in ('maxdiff', 'conjoint'):
        check(data.get('version') == version, 'Choices must reference the generated design version.')
    result = METHODS[method](design, data, random.Random(version))
    return {'method': method, 'version': version, **result}
