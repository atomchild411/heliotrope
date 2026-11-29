#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
# Copyright (c) 2026 atomchild411
"""Summarize a conformance run: OUT/summary.txt and OUT/failures.txt.

    summary.py OUT [BASELINE_OUT]

With a baseline run, also lists what changed: subtests or test262 tests
that passed there and fail now (regressions), and the other way round.
"""

import json
import os
import sys
from collections import defaultdict

HARNESS = {0: 'OK', 1: 'ERROR', 2: 'TIMEOUT', 3: 'PRECONDITION_FAILED'}
SUBTEST = {0: 'PASS', 1: 'FAIL', 2: 'TIMEOUT', 3: 'NOTRUN', 4: 'PRECONDITION_FAILED'}


def load(out):
    """{key: status} for every subtest and test262 test (the last result wins),
    plus the page records."""
    results, pages = {}, {}
    with open(os.path.join(out, 'results.jsonl')) as f:
        for line in f:
            r = json.loads(line)
            if r['kind'] == 'wpt':
                pages[r['url']] = r
                if r['status'] in ('NO_RESULT', 'HANG', 'CRASH'):
                    results[(r['url'], None)] = r['status']
                    continue
                for s in r.get('subtests') or []:
                    results[(r['url'], s['name'])] = SUBTEST.get(s['status'], str(s['status']))
                if not r.get('subtests'):
                    results[(r['url'], None)] = HARNESS.get(r['status'], str(r['status']))
            else:
                results[(r['url'], None)] = r['status']
                pages[r['url']] = r
    return results, pages


def group(url):
    """The folder a result is counted under: two levels for wpt, three for test262."""
    parts = url.strip('/').split('/')
    if parts[0] == 'test':
        return '/'.join(parts[:3])
    return '/'.join(parts[:2]) if len(parts) > 2 else parts[0]


def main():
    out = sys.argv[1]
    results, pages = load(out)
    counts = defaultdict(lambda: defaultdict(int))
    for (url, _), st in results.items():
        counts[group(url)][st] += 1
    lines = []
    total = defaultdict(int)
    for g in sorted(counts):
        c = counts[g]
        n = sum(c.values())
        for k, v in c.items():
            total[k] += v
        good = c['PASS'] + c['OK']
        lines.append('%-48s %6d/%-6d %5.1f%%  %s' % (
            g, good, n, 100.0 * good / n if n else 0,
            ' '.join('%s %d' % (k, v) for k, v in sorted(c.items()) if k not in ('PASS', 'OK'))))
    n = sum(total.values())
    good = total['PASS'] + total['OK']
    lines.append('%-48s %6d/%-6d %5.1f%%  %s' % (
        'TOTAL', good, n, 100.0 * good / n if n else 0,
        ' '.join('%s %d' % (k, v) for k, v in sorted(total.items()) if k not in ('PASS', 'OK'))))
    harness_bad = [(u, p['status']) for u, p in sorted(pages.items())
                   if p['kind'] == 'wpt' and p['status'] not in (0,)]
    if harness_bad:
        lines.append('')
        lines.append('WPT pages that did not finish normally:')
        lines += ['  %-20s %s' % (HARNESS.get(s, s), u) for u, s in harness_bad]
    if len(sys.argv) > 2:
        base, _ = load(sys.argv[2])
        worse = sorted(k for k, v in results.items() if v not in ('PASS', 'OK') and base.get(k) in ('PASS', 'OK'))
        better = sorted(k for k, v in results.items() if v in ('PASS', 'OK') and base.get(k) not in (None, 'PASS', 'OK'))
        lines.append('')
        lines.append('Against %s: %d newly failing, %d newly passing' % (sys.argv[2], len(worse), len(better)))
        lines += ['  worse  %s %s' % (u, n or '') for u, n in worse]
        lines += ['  better %s %s' % (u, n or '') for u, n in better]
    text = '\n'.join(lines) + '\n'
    open(os.path.join(out, 'summary.txt'), 'w').write(text)
    with open(os.path.join(out, 'failures.txt'), 'w') as f:
        for u, p in sorted(pages.items()):
            if p['kind'] == 'wpt':
                for s in p.get('subtests') or []:
                    if s['status'] != 0:
                        f.write('%s\t%s\t%s\t%s\n' % (SUBTEST.get(s['status']), u, s['name'], s.get('message') or ''))
                if p['status'] not in (0,):
                    f.write('%s\t%s\t(page)\t%s\n' % (HARNESS.get(p['status'], p['status']), u, p.get('message') or ''))
            elif p['status'] not in ('PASS', 'SKIP'):
                f.write('%s\t%s\t\t%s\n' % (p['status'], u, p.get('message') or ''))
    sys.stdout.write(text)


if __name__ == '__main__':
    main()
