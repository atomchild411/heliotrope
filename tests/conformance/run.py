#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
# Copyright (c) 2026 atomchild411
"""Run a conformance list in heliotrope and watch it.

Starts serve.py, starts heliotrope at the server's /__start with the
command given after '--' (the URL is appended), and keeps the run going:
when nothing is reported for --stall seconds (a hung or crashed page), it
stops that heliotrope, tells the server the current test was lost, and
starts heliotrope again at /__next. When the list is done it stops
heliotrope and writes OUT/summary.txt (summary.py).

    run.py --wpt DIR --test262 DIR --list LIST --out DIR --url-host ADDR \\
        [--kill 'doas kill'] -- COMMAND...

The command must keep heliotrope's process group (or its children) findable
from the pid this script starts: they are stopped by pid, the started
process and every descendant, with --kill.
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


def descendants(pid):
    """pid and every process below it, from ps."""
    out = subprocess.run(['ps', '-ax', '-o', 'pid=,ppid='], capture_output=True, text=True).stdout
    kids = {}
    for line in out.splitlines():
        p = line.split()
        if len(p) == 2:
            kids.setdefault(int(p[1]), []).append(int(p[0]))
    found, todo = [], [pid]
    while todo:
        p = todo.pop()
        found.append(p)
        todo += kids.get(p, [])
    return found


def stop(proc, kill):
    if proc is None or proc.poll() is not None:
        return
    pids = descendants(proc.pid)
    log('stopping heliotrope: pids', ' '.join(map(str, pids)))
    subprocess.run(kill.split() + ['-TERM'] + [str(p) for p in reversed(pids)],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(20):
        if proc.poll() is not None:
            break
        time.sleep(0.5)
    left = [p for p in pids if subprocess.run(['ps', '-p', str(p)], capture_output=True).returncode == 0]
    if left:
        subprocess.run(kill.split() + ['-KILL'] + [str(p) for p in left],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
    ap.add_argument('--stall', type=int, default=300, help='seconds without a result before a restart')
    ap.add_argument('--max-hours', type=float, default=12)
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
                               '--port', str(a.port)], stdout=srv_log, stderr=srv_log)
    base = 'http://%s:%d' % (a.url_host, a.port)
    time.sleep(3)
    browser_log = open(os.path.join(a.out, 'heliotrope.log'), 'a')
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
        last_count, last_change = -1, time.time()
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
                last_count, last_change = count, time.time()
            gone = proc.poll() is not None
            if gone or time.time() - last_change > a.stall:
                log('heliotrope %s at entry %d of %d; restarting' % (
                    'exited' if gone else 'stalled', p['next'], p['total']))
                stop(proc, a.kill)
                restarts += 1
                proc = launch('/__lost')
                last_change = time.time()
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
