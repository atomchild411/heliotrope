#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
# Copyright (c) 2026 atomchild411
"""Run a conformance list in heliotrope and watch it.

Starts serve.py, starts heliotrope at the server's /__start with the
command given after '--' (the URL is appended), and keeps the run going.
Test pages call the server every few seconds while they run. When they
fall quiet for --quiet seconds (the page process crashed or hung), or a
page runs longer than --stall seconds, it stops that heliotrope, tells the
server the test was lost (CRASH when heliotrope's log says the page process
crashed, HANG otherwise), and starts heliotrope again at the next test.
When the list is done it stops heliotrope and writes OUT/summary.txt
(summary.py).

    run.py --wpt DIR --test262 DIR --list LIST --out DIR --url-host ADDR \\
        [--kill 'doas kill'] -- COMMAND...

heliotrope is started in a process group of its own, and stopped by
signalling that group with --kill (for example 'doas kill' when it runs as
another user). Re-running with the same --out resumes: tests with results
are skipped, and tests that never reported are tried again.
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


def group_members(pgid):
    """The processes in a process group, from ps."""
    out = subprocess.run(['ps', '-ax', '-o', 'pid=', '-o', 'pgid='], capture_output=True, text=True).stdout
    return [int(p) for p, g in (l.split() for l in out.splitlines() if len(l.split()) == 2) if int(g) == pgid]


def alive(proc):
    """The members of heliotrope's process group still running (the started
    process is reaped first, so that it does not count as a zombie)."""
    proc.poll()
    return group_members(proc.pid)


def stop(proc, kill):
    """Stop heliotrope: every process in the group it was started in. A
    launcher may exit and leave the browser re-parented to init, but the
    browser and its WebKit processes stay in that group."""
    if proc is None:
        return
    pgid = proc.pid  # start_new_session: the group is the started process's pid
    members = group_members(pgid)
    if members:
        log('stopping heliotrope: process group %d (%s)' % (pgid, ' '.join(map(str, members))))
        subprocess.run(kill.split() + ['-TERM', '-%d' % pgid],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(20):
            if not alive(proc):
                break
            time.sleep(0.5)
        if alive(proc):
            subprocess.run(kill.split() + ['-KILL', '-%d' % pgid],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(1)
        left = alive(proc)
        if left:
            log('WARNING: still running in group %d: %s' % (pgid, ' '.join(map(str, left))))
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def progress(out):
    try:
        with open(os.path.join(out, 'progress.json')) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--wpt', required=True)
    ap.add_argument('--test262', required=True)
    ap.add_argument('--list', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--port', type=int, default=8790)
    ap.add_argument('--url-host', required=True, help='the address heliotrope reaches the server at')
    ap.add_argument('--quiet', type=int, default=60, help='seconds without a sign of life before a restart')
    ap.add_argument('--stall', type=int, default=900, help='seconds one entry may take before a restart')
    ap.add_argument('--max-hours', type=float, default=12)
    ap.add_argument('--batch', type=int, default=40, help='test262 tests per batch page')
    ap.add_argument('--kill', default='kill', help="command to signal heliotrope's processes")
    ap.add_argument('cmd', nargs=argparse.REMAINDER)
    a = ap.parse_args()
    cmd = a.cmd[1:] if a.cmd[:1] == ['--'] else a.cmd
    if not cmd:
        raise SystemExit('give the heliotrope command after --')
    os.makedirs(a.out, exist_ok=True)
    srv_log = open(os.path.join(a.out, 'server.log'), 'a')
    server = subprocess.Popen([sys.executable, '-I', os.path.join(HERE, 'serve.py'), '--wpt', a.wpt,
                               '--test262', a.test262, '--list', a.list, '--out', a.out,
                               '--port', str(a.port), '--batch', str(a.batch)], stdout=srv_log, stderr=srv_log)
    base = 'http://%s:%d' % (a.url_host, a.port)
    time.sleep(3)
    log_path = os.path.join(a.out, 'heliotrope.log')
    browser_log = open(log_path, 'a')

    def crashed_since(offset):
        """Whether heliotrope logged a page-process crash after offset."""
        try:
            with open(log_path, 'rb') as f:
                f.seek(offset)
                return b'Web process ended' in f.read()
        except OSError:
            return False
    proc, restarts, deadline = None, 0, time.time() + a.max_hours * 3600

    def launch(where):
        log('starting heliotrope at', base + where)
        return subprocess.Popen(cmd + [base + where], stdout=browser_log, stderr=browser_log,
                                stdin=subprocess.DEVNULL, start_new_session=True)

    def quit(*_):
        stop(proc, a.kill)
        server.terminate()
        raise SystemExit(1)
    signal.signal(signal.SIGTERM, quit)
    signal.signal(signal.SIGINT, quit)

    try:
        proc = launch('/__start')
        last_count, last_change, log_mark = -1, time.time(), os.path.getsize(log_path)
        while True:
            time.sleep(10)
            p = progress(a.out)
            if p is None:
                continue
            if p['done']:
                log('done: %d of %d reported' % (p['reported'], p['total']))
                break
            count = p['reported'] * 1000000 + p['next']
            if count != last_count:
                last_count, last_change, log_mark = count, time.time(), os.path.getsize(log_path)
            now = time.time()
            gone = not alive(proc)
            quiet = now - max(last_change, p.get('alive', 0)) > a.quiet
            if gone or quiet or now - last_change > a.stall:
                why = 'CRASH' if gone or crashed_since(log_mark) else 'HANG'
                log('heliotrope %s at entry %d of %d (%s); restarting' % (
                    'exited' if gone else 'went quiet' if quiet else 'stalled', p['next'], p['total'], why))
                stop(proc, a.kill)
                restarts += 1
                proc = launch('/__lost?why=' + why)
                last_change, log_mark = time.time(), os.path.getsize(log_path)
            if time.time() > deadline:
                log('out of time')
                break
    finally:
        stop(proc, a.kill)
        server.terminate()
    log('restarts: %d' % restarts)
    subprocess.run([sys.executable, '-I', os.path.join(HERE, 'summary.py'), a.out])


if __name__ == '__main__':
    main()
