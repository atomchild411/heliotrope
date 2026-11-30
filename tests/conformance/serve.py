#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
# Copyright (c) 2026 atomchild411
"""Conformance test server for heliotrope: web-platform-tests and test262.

The browser is pointed at /__start once and then runs the whole list by
itself. Each WPT page gets our testharnessreport.js, which posts the page's
results to /__result and moves on to /__next. test262 tests run in batches:
a batch page loads each test in an iframe, collects what it reports, posts
the batch and moves on.

    serve.py --wpt DIR --test262 DIR --list LIST --out DIR [--port N]

LIST names what to run, one entry a line ('#' starts a comment):

    wpt domparsing/                    every testharness test under a folder
    wpt encoding/api-basics.any.html   one test
    t262 test/built-ins/DataView/      every test262 test under a folder
    skip encoding/legacy-mb-*/*-errors-*   leave out what matches (a glob on
                                       the path, without the query)

Results go to OUT/results.jsonl, one JSON object a page or a test262 test;
OUT/progress.json says how far the run is, for the driver (run.py). Test
pages call /__alive every few seconds, so the driver can tell a slow page
from one that crashed or hung.
"""

import argparse
import fnmatch
import html
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TIMEOUT_MULTIPLIER = 3      # testharness.js timeouts: 10 s becomes 30 s
T262_BATCH = 40             # test262 tests per batch page
T262_TEST_TIMEOUT = 30000   # ms a test262 test may take (async ones wait for $DONE)

# No charset on test files, as wptserve: a page's <meta charset> (or its
# .headers file) decides, and the legacy encoding tests depend on that.
TYPES = {
    '.html': 'text/html', '.htm': 'text/html',
    '.xhtml': 'application/xhtml+xml', '.xht': 'application/xhtml+xml',
    '.svg': 'image/svg+xml', '.xml': 'application/xml', '.js': 'text/javascript',
    '.mjs': 'text/javascript', '.css': 'text/css', '.json': 'application/json',
    '.png': 'image/png', '.gif': 'image/gif', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
    '.webp': 'image/webp', '.ico': 'image/x-icon', '.txt': 'text/plain',
    '.woff': 'font/woff', '.woff2': 'font/woff2', '.ttf': 'font/ttf', '.otf': 'font/otf',
    '.wasm': 'application/wasm',
}

# Tells the server, every few seconds, that the page is still running.
ALIVE_JS = ("setInterval(function () { var a = new XMLHttpRequest(); "
            "a.open('GET', '/__alive', true); a.send(); }, 5000);")

# What a test that never reported is recorded as: it hung, its page process
# crashed, or the run was stopped while it ran.
LOST = ('NO_RESULT', 'HANG', 'CRASH')

REPORT_JS = r"""
// testharnessreport.js for heliotrope's conformance runner: post the
// results, then go on to the next test. Only the top-level page reports.
(function () {
    if (window !== window.top)
        return;
    setup({output: true, timeout_multiplier: %d});
    add_completion_callback(function (tests, status) {
        var r = {kind: 'wpt', url: location.pathname + location.search,
                 status: status.status, message: status.message || null,
                 subtests: tests.map(function (t) {
                     return {name: t.name, status: t.status, message: t.message || null};
                 })};
        var x = new XMLHttpRequest();
        x.open('POST', '/__result', true);
        x.setRequestHeader('Content-Type', 'application/json');
        x.onloadend = function () { setTimeout(function () { location.replace('/__next'); }, 50); };
        x.send(JSON.stringify(r));
    });
    %s
})();
""" % (TIMEOUT_MULTIPLIER, ALIVE_JS)

# $262, test262's host object, for one window. Its source is put into each
# new realm too (createRealm).
HOST_JS = r"""
function __t262host(win) {
    var doc = win.document;
    var $262 = {
        global: win,
        gc: function () { throw new win.Test262Error('$262.gc is not available here'); },
        evalScript: function (src) {
            var err = null, old = win.onerror;
            win.onerror = function (m, s, l, c, e) { err = e || new win.SyntaxError(String(m)); return true; };
            var s = doc.createElement('script');
            s.text = src;
            (doc.body || doc.documentElement).appendChild(s);
            win.onerror = old;
            if (err)
                throw err;
        },
        createRealm: function () {
            var f = doc.createElement('iframe');
            f.style.display = 'none';
            (doc.body || doc.documentElement).appendChild(f);
            var w = f.contentWindow;
            w.eval(__t262host.toString() + '\n__t262host(window);');
            return w.$262;
        },
        detachArrayBuffer: function (ab) {
            if (typeof win.structuredClone !== 'function')
                throw new win.Test262Error('no structuredClone to detach with');
            win.structuredClone(ab, {transfer: [ab]});
            return null;
        },
        IsHTMLDDA: doc.all,
        agent: {}
    };
    win.$262 = $262;
    return $262;
}
__t262host(window);
"""


def log(*a):
    print(time.strftime('%H:%M:%S'), *a, file=sys.stderr, flush=True)


class Run:
    """The queue of entries, where the run is, and the results file."""

    def __init__(self, entries, out, batch=T262_BATCH):
        self.entries = entries
        self.batch = batch
        self.i = 0
        self.current = None      # (index, count) handed out last
        self.reported = set()    # indexes with results
        self.lock = threading.Lock()
        os.makedirs(out, exist_ok=True)
        self.out = out
        self.results = open(os.path.join(out, 'results.jsonl'), 'a')
        self.started = time.time()
        self.alive = time.time()  # the last /__alive or page handed out
        self.write_progress()

    def write_progress(self):
        # Done once the last entry has reported, or been recorded as lost.
        p = {'done': self.i >= len(self.entries) and not self.current,
             'next': self.i, 'total': len(self.entries),
             'reported': len(self.reported), 'time': time.time(), 'alive': self.alive}
        tmp = os.path.join(self.out, 'progress.json.tmp')
        with open(tmp, 'w') as f:
            json.dump(p, f)
        os.replace(tmp, os.path.join(self.out, 'progress.json'))

    def record(self, obj):
        obj['time'] = round(time.time() - self.started, 1)
        self.results.write(json.dumps(obj) + '\n')
        self.results.flush()

    def ping(self):
        with self.lock:
            self.alive = time.time()
            self.write_progress()

    def lost(self, why='NO_RESULT'):
        """The browser never reported on what it was given last (it hung or
        crashed): record that, so the run moves past it."""
        if why not in LOST:
            why = 'NO_RESULT'
        with self.lock:
            if not self.current:
                return
            start, n = self.current
            for k in range(start, start + n):
                if k not in self.reported:
                    kind, path = self.entries[k]
                    self.record({'kind': kind, 'url': path, 'status': why})
                    self.reported.add(k)
            self.current = None
            self.write_progress()

    def next(self):
        """The URL of what to run next, or None at the end."""
        with self.lock:
            if self.current:  # given out and never reported (a page that went elsewhere)
                start, n = self.current
                for k in range(start, start + n):
                    if k not in self.reported:
                        kind, path = self.entries[k]
                        self.record({'kind': kind, 'url': path, 'status': 'NO_RESULT'})
                        self.reported.add(k)
                self.current = None
            if self.i >= len(self.entries):
                self.write_progress()
                return None
            kind, path = self.entries[self.i]
            if kind == 'wpt':
                self.current = (self.i, 1)
                url = path
            else:
                n = 1
                while (n < self.batch and self.i + n < len(self.entries)
                       and self.entries[self.i + n][0] == 't262'):
                    n += 1
                self.current = (self.i, n)
                url = '/__t262batch?start=%d&n=%d' % (self.i, n)
            self.i += self.current[1]
            self.alive = time.time()
            self.write_progress()
            return url

    def report(self, data):
        with self.lock:
            items = data if isinstance(data, list) else [data]
            for obj in items:
                self.record(obj)
            if self.current:
                start, n = self.current
                for k in range(start, start + n):
                    self.reported.add(k)
                self.current = None
            self.write_progress()


# ---- web-platform-tests ----------------------------------------------------

def wpt_meta(js_path):
    """// META: lines of a .any.js or .window.js test."""
    meta = []
    with open(js_path, encoding='utf-8', errors='replace') as f:
        for line in f:
            m = re.match(r'//\s*META:\s*(\w+)=(.*)$', line.strip())
            if m:
                meta.append((m.group(1), m.group(2).strip()))
            elif line.strip() and not line.startswith('//'):
                break
    return meta


def wpt_tests(root, rel):
    """The testharness tests at or under rel, as URL paths."""
    full = os.path.join(root, rel)
    files = []
    if os.path.isfile(full):
        files = [rel]
    elif os.path.isfile(os.path.join(root, re.sub(r'\.(any|window)\.html$', r'.\1.js', rel))):
        return [ '/' + rel ]
    else:
        for d, dirs, names in os.walk(full):
            dirs[:] = sorted(x for x in dirs if x not in ('resources', 'support', 'tools', 'reference')
                             and not x.startswith('.'))
            for n in sorted(names):
                if n.startswith('.'):  # ._ files from a copy made on a Mac, and the like
                    continue
                files.append(os.path.relpath(os.path.join(d, n), root))
    urls = []
    for f in files:
        p = os.path.join(root, f)
        base = os.path.basename(f)
        if '-manual' in base or re.search(r'-ref\.|-notref\.', base):
            continue
        if base.endswith('.any.js') or base.endswith('.window.js'):
            meta = wpt_meta(p)
            glob = [v for k, v in meta if k == 'global']
            if base.endswith('.any.js') and glob and not any(
                    g in ('window', 'default') or g.startswith('window') or g == 'default'
                    for g in re.split(r'\s*,\s*', glob[0])):
                continue
            page = '/' + f[:-3] + '.html'
            variants = [v for k, v in meta if k == 'variant'] or ['']
            urls += [page + v for v in variants]
        elif re.search(r'\.(html|htm|xhtml|xht|svg)$', base):
            try:
                text = open(p, encoding='utf-8', errors='replace').read()
            except OSError:
                continue
            if 'testharness.js' not in text:
                continue
            variants = re.findall(r'<meta\s+name=["\']?variant["\']?\s+content=["\']([^"\']*)["\']', text)
            urls += ['/' + f + v for v in (variants or [''])]
    return urls


def wpt_wrapper(js_rel, meta):
    """The page wptserve makes for a .any.js or .window.js test."""
    timeout = '<meta name=timeout content=long>' if ('timeout', 'long') in meta else ''
    scripts = ''.join('<script src="%s"></script>\n' % html.escape(v) for k, v in meta if k == 'script')
    title = [v for k, v in meta if k == 'title']
    return ('<!doctype html>\n<meta charset=utf-8>\n%s<title>%s</title>\n'
            '<script>self.GLOBAL = {isWindow: function() { return true; }, '
            'isWorker: function() { return false; }, isShadowRealm: function() { return false; }};</script>\n'
            '<script src="/resources/testharness.js"></script>\n'
            '<script src="/resources/testharnessreport.js"></script>\n%s'
            '<div id=log></div>\n<script src="/%s"></script>\n'
            % (timeout, html.escape(title[0] if title else js_rel), scripts, html.escape(js_rel)))


def substitute(text, host, port, query):
    """The few wptserve .sub. substitutions these tests use."""
    q = urllib.parse.parse_qs(query)

    def one(m):
        expr = m.group(1).strip()
        if expr in ('host', 'domains[]', "domains['']", 'domains[""]'):
            return host
        if re.match(r'ports\[(http|ws)\]\[0\]', expr):
            return str(port)
        if expr.startswith('location['):
            k = expr[9:-1].strip('\'"')
            return {'host': '%s:%d' % (host, port), 'hostname': host, 'port': str(port),
                    'scheme': 'http', 'server': 'http://%s:%d' % (host, port)}.get(k, '')
        g = re.match(r'GET\[(\w+)\]', expr)
        if g:
            return q.get(g.group(1), [''])[0]
        return m.group(0)
    return re.sub(r'\{\{([^}]*)\}\}', one, text)


# ---- test262 ---------------------------------------------------------------

def t262_meta(path):
    text = open(path, encoding='utf-8', errors='replace').read()
    m = re.search(r'/\*---(.*?)---\*/', text, re.S)
    meta = {'includes': [], 'flags': [], 'features': [], 'negative': None}
    if not m:
        return meta, text
    y = m.group(1)
    for key in ('includes', 'flags', 'features'):
        flow = re.search(r'^\s*%s:\s*\[(.*?)\]' % key, y, re.M | re.S)
        if flow:
            meta[key] = [s.strip().strip('\'"') for s in flow.group(1).split(',') if s.strip()]
            continue
        block = re.search(r'^\s*%s:\s*\n((?:\s+-\s*.*\n?)+)' % key, y, re.M)
        if block:
            meta[key] = [s.strip()[1:].strip().strip('\'"') for s in block.group(1).splitlines() if s.strip()]
    neg = re.search(r'^\s*negative:\s*\n((?:\s+\w+:.*\n?)+)', y, re.M)
    if neg:
        d = dict(re.findall(r'(\w+):\s*(\S+)', neg.group(1)))
        meta['negative'] = {'phase': d.get('phase'), 'type': d.get('type')}
    return meta, text


def t262_tests(root, rel):
    full = os.path.join(root, rel)
    if os.path.isfile(full):
        return [rel]
    out = []
    for d, dirs, names in os.walk(full):
        dirs[:] = sorted(x for x in dirs if not x.startswith('.'))
        for n in sorted(names):
            if n.endswith('.js') and '_FIXTURE' not in n and not n.startswith('.'):
                out.append(os.path.relpath(os.path.join(d, n), root))
    return out


def t262_page(rel, meta):
    """The page for one test262 test: harness, includes, then the test."""
    flags = meta['flags']
    neg = meta['negative']
    head = ('<!doctype html><meta charset=utf-8><body><script>\n'
            'var __done = false, __async = %s, __neg = %s, __path = %s;\n'
            'function __report(status, message) {\n'
            '  if (__done) return; __done = true;\n'
            '  parent.postMessage({t262: true, path: __path, status: status, message: message || null}, "*");\n'
            '}\n'
            'function __fail(e) {\n'
            '  var name = e && e.constructor && e.constructor.name || (e && e.name) || String(e);\n'
            '  if (__neg) {\n'
            '    if (name === __neg.type) __report("PASS");\n'
            '    else __report("FAIL", "expected " + __neg.type + ", got " + name + ": " + (e && e.message));\n'
            '  } else __report("FAIL", name + ": " + (e && e.message));\n'
            '}\n'
            'window.onerror = function (m, s, l, c, e) { __fail(e || {name: String(m), message: String(m)}); return true; };\n'
            'window.addEventListener("unhandledrejection", function (ev) { __fail(ev.reason); });\n'
            'function $DONE(err) {\n'
            '  if (err) __fail(err);\n'
            '  else if (__neg) __report("FAIL", "expected " + __neg.type + " but nothing was thrown");\n'
            '  else __report("PASS");\n'
            '}\n'
            '%s</script>\n'
            % ('true' if 'async' in flags else 'false', json.dumps(neg), json.dumps(rel), HOST_JS))
    inc = []
    if 'raw' not in flags:
        inc = ['assert.js', 'sta.js'] + (['doneprintHandle.js'] if 'async' in flags else []) + meta['includes']
    body = ''.join('<script src="/t262h/%s"></script>\n' % html.escape(i) for i in inc)
    strict = 'strict=1' if 'onlyStrict' in flags else 'strict=0'
    body += '<script src="/t262src/%s?%s"></script>\n' % (urllib.parse.quote(rel), strict)
    tail = ('<script>if (!__async) { if (__neg) __report("FAIL", "expected " + __neg.type + " but nothing was thrown");'
            ' else __report("PASS"); }</script>\n')
    return head + body + tail


BATCH_PAGE = r"""<!doctype html><meta charset=utf-8><title>test262 %(start)d-%(end)d</title>
<body style="font-family:sans-serif"><p id=s>test262 %(start)d to %(end)d</p>
<script>
var tests = %(tests)s, results = [], i = 0, timer = null, frame = null;
function done() {
    var x = new XMLHttpRequest();
    x.open('POST', '/__result', true);
    x.setRequestHeader('Content-Type', 'application/json');
    x.onloadend = function () { setTimeout(function () { location.replace('/__next'); }, 50); };
    x.send(JSON.stringify(results));
}
function finish(status, message) {
    clearTimeout(timer);
    results.push({kind: 't262', url: tests[i].path, status: status, message: message || null});
    if (frame) { frame.remove(); frame = null; }
    i++;
    setTimeout(run, 0);
}
window.addEventListener('message', function (ev) {
    if (!ev.data || !ev.data.t262 || i >= tests.length || ev.data.path !== tests[i].path) return;
    finish(ev.data.status, ev.data.message);
});
function run() {
    if (i >= tests.length) { done(); return; }
    var t = tests[i];
    document.getElementById('s').textContent = 'test262 ' + (i + %(start)d) + ': ' + t.path;
    if (t.skip) { finish('SKIP', t.skip); return; }
    frame = document.createElement('iframe');
    frame.src = '/t262/' + encodeURI(t.path);
    timer = setTimeout(function () { finish('TIMEOUT'); }, %(timeout)d);
    document.body.appendChild(frame);
}
run();
%(alive)s
</script>
"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'heliotrope-conformance/1'

    def log_message(self, fmt, *args):
        if self.server.verbose:
            log(self.address_string(), fmt % args)

    def send(self, code, body, ctype='text/html; charset=utf-8', headers=()):
        if isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def redirect(self, url):
        self.send(302, '', headers=[('Location', url)])

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        data = self.rfile.read(n)
        url = urllib.parse.urlsplit(self.path)
        if url.path == '/__result':
            try:
                self.server.run.report(json.loads(data))
            except ValueError as e:
                log('bad result:', e)
            self.send(200, 'ok', 'text/plain')
        elif url.path == '/__lost':
            self.server.run.lost(urllib.parse.parse_qs(url.query).get('why', [''])[0])
            self.send(200, 'ok', 'text/plain')
        else:
            self.send(404, 'not found', 'text/plain')

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(url.path)
        srv = self.server
        if path in ('/__start', '/__next'):
            nxt = srv.run.next()
            if nxt is None:
                self.send(200, '<!doctype html><title>Conformance run done</title><h1>Done</h1>')
            else:
                self.redirect(nxt)
            return
        if path == '/__lost':
            srv.run.lost(urllib.parse.parse_qs(url.query).get('why', [''])[0])
            self.redirect('/__next')
            return
        if path == '/__alive':
            srv.run.ping()
            self.send(200, 'ok', 'text/plain')
            return
        if path == '/__t262batch':
            q = urllib.parse.parse_qs(url.query)
            start, n = int(q['start'][0]), int(q['n'][0])
            tests = []
            for kind, rel in srv.run.entries[start:start + n]:
                meta, _ = t262_meta(os.path.join(srv.t262, rel))
                skip = None
                if 'module' in meta['flags']:
                    skip = 'module tests are not run yet'
                elif 'CanBlockIsTrue' in meta['flags']:
                    skip = 'needs a blocking agent'
                elif any(f in srv.t262_skip for f in meta['features']):
                    skip = 'feature skipped: ' + ','.join(f for f in meta['features'] if f in srv.t262_skip)
                tests.append({'path': rel, 'skip': skip})
            self.send(200, BATCH_PAGE % {'start': start, 'end': start + n - 1, 'tests': json.dumps(tests),
                                         'timeout': T262_TEST_TIMEOUT, 'alive': ALIVE_JS})
            return
        if path.startswith('/t262/'):
            rel = path[len('/t262/'):]
            meta, _ = t262_meta(os.path.join(srv.t262, rel))
            self.send(200, t262_page(rel, meta))
            return
        if path.startswith('/t262src/'):
            rel = path[len('/t262src/'):]
            text = open(os.path.join(srv.t262, rel), encoding='utf-8', errors='replace').read()
            if 'strict=1' in url.query:
                text = '"use strict";\n' + text
            self.send(200, text, 'text/javascript; charset=utf-8')
            return
        if path.startswith('/t262h/'):
            f = os.path.join(srv.t262, 'harness', os.path.basename(path))
            if os.path.isfile(f):
                self.send(200, open(f, 'rb').read(), 'text/javascript; charset=utf-8')
            else:
                self.send(404, 'no such harness file', 'text/plain')
            return
        if path == '/resources/testharnessreport.js':
            self.send(200, REPORT_JS, 'text/javascript; charset=utf-8')
            return
        self.wpt_file(path, url.query)

    def wpt_file(self, path, query):
        root = self.server.wpt
        rel = os.path.normpath(path.lstrip('/'))
        if rel.startswith('..'):
            self.send(403, 'no', 'text/plain')
            return
        full = os.path.join(root, rel)
        m = re.match(r'(.*\.(any|window))\.html$', rel)
        if m and not os.path.exists(full) and os.path.isfile(os.path.join(root, m.group(1) + '.js')):
            js = m.group(1) + '.js'
            self.send(200, wpt_wrapper(js, wpt_meta(os.path.join(root, js))))
            return
        if os.path.isdir(full):
            full = os.path.join(full, 'index.html')
        if not os.path.isfile(full):
            self.send(404, 'not found: ' + html.escape(path), 'text/plain')
            return
        body = open(full, 'rb').read()
        ext = os.path.splitext(full)[1].lower()
        ctype = TYPES.get(ext, 'application/octet-stream')
        headers = []
        if os.path.isfile(full + '.headers'):
            for line in open(full + '.headers', encoding='utf-8', errors='replace'):
                if ':' in line:
                    k, v = line.split(':', 1)
                    if k.strip().lower() == 'content-type':
                        ctype = v.strip()
                    else:
                        headers.append((k.strip(), v.strip()))
        if '.sub.' in os.path.basename(full):
            host = self.headers.get('Host', '').split(':')[0] or self.server.host
            body = substitute(body.decode('utf-8', 'replace'), host, self.server.server_port, query).encode('utf-8')
        self.send(200, body, ctype, headers)


def read_list(path, wpt, t262):
    entries, skips = [], []
    for line in open(path):
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        kind, rel = line.split(None, 1)
        if kind == 'wpt':
            entries += [('wpt', u) for u in wpt_tests(wpt, rel)]
        elif kind == 't262':
            entries += [('t262', r) for r in t262_tests(t262, rel)]
        elif kind == 'skip':
            skips.append(rel)
        else:
            raise SystemExit('unknown entry kind %r in %s' % (kind, path))
    return [(k, p) for k, p in entries
            if not any(fnmatch.fnmatchcase(p.lstrip('/').split('?')[0], g) for g in skips)]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--wpt', required=True)
    ap.add_argument('--test262', required=True)
    ap.add_argument('--list', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--host', default='0.0.0.0')
    ap.add_argument('--port', type=int, default=8790)
    ap.add_argument('--skip-features', default='Atomics.waitAsync,SharedArrayBuffer,tail-call-optimization',
                    help='test262 features not to run (comma-separated)')
    ap.add_argument('--batch', type=int, default=T262_BATCH,
                    help='test262 tests per batch page (1 finds the one that hangs a batch)')
    ap.add_argument('-v', '--verbose', action='store_true')
    a = ap.parse_args()
    entries = read_list(a.list, a.wpt, a.test262)
    done = set()
    try:  # resuming: what already has a result is not run again; what never reported is
        for line in open(os.path.join(a.out, 'results.jsonl')):
            r = json.loads(line)
            if r.get('status') not in LOST:
                done.add(r['url'])
            else:
                done.discard(r['url'])
    except OSError:
        pass
    if done:
        before = len(entries)
        entries = [e for e in entries if e[1] not in done]
        log('resuming: %d of %d entries already have results' % (before - len(entries), before))
    log('%d entries: %d wpt pages, %d test262 tests' % (
        len(entries), sum(1 for k, _ in entries if k == 'wpt'), sum(1 for k, _ in entries if k == 't262')))
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    srv.daemon_threads = True
    srv.run = Run(entries, a.out, max(1, a.batch))
    srv.wpt, srv.t262, srv.host, srv.verbose = a.wpt, a.test262, a.host, a.verbose
    srv.t262_skip = set(f for f in a.skip_features.split(',') if f)
    with open(os.path.join(a.out, 'entries.json'), 'w') as f:
        json.dump(entries, f)
    log('serving on %s:%d' % (a.host, a.port))
    srv.serve_forever()


if __name__ == '__main__':
    main()
