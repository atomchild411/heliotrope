# Conformance tests

web-platform-tests and test262 run inside heliotrope itself, on IRIX. These
tests find the bugs that come from porting, such as byte order and the MIPS
JIT, before a web site does (#19).

## How it works

- `serve.py` serves local checkouts of
  [web-platform-tests](https://github.com/web-platform-tests/wpt) and
  [test262](https://github.com/tc39/test262).
  - **WPT:** each page gets the runner's own `testharnessreport.js`, which
    posts the page's results to `/__result` and goes on to `/__next`.
  - **test262:** tests run in batches of 40. A batch page loads each test in
    an iframe, with a `$262` host object and the harness files the test asks
    for, then posts the batch. Module tests and tests that need a blocking
    agent are skipped for now.
- `run.py` starts the server and heliotrope (the command given after `--`).
  Test pages call `/__alive` every 5 s. When they fall quiet for `--quiet`
  seconds (60), or one page runs past `--stall` seconds (900), the runner
  stops heliotrope's process group, records the test as `CRASH` (heliotrope
  logged a page-process crash) or `HANG`, and starts again at the next
  test. Re-running with the same output folder resumes, and tries those
  tests again.
- `summary.py OUT [BASELINE]` writes `OUT/summary.txt`, with pass rates per
  folder and the pages that didn't finish normally, and `OUT/failures.txt`,
  with every failing subtest and its message. Given a baseline run, it also
  lists what got worse and what got better.

`lists/` holds the test lists:
- **`core.list`:** the parser and encoding folders, CSS selectors, and the
  byte-handling parts of test262. Of the East Asian encodings it runs one
  decode, form-encode and href-encode set for each.
- **`legacy-encodings.list`:** every East Asian encoding page, with each
  label alias and the error pages for every Han and Hangul character
  (about 1,100 pages, around 10 hours on a slow machine).

A list line is `wpt PATH`, `t262 PATH` or `skip GLOB`; a skip leaves out
the tests whose path, without the query, matches the glob.

When copying the suites from a Mac, set `COPYFILE_DISABLE=1` for `tar`, so
no `._` files come along (the server ignores dot files anyway).

## Running

Check out the two suites. A sparse WPT checkout with `resources`, `common`,
`fonts`, `images` and the folders in the list is enough. Serve them on an
address heliotrope can reach, and run, for example on a FreeBSD host with
IRIX in a jail:

    python3 -I run.py --wpt wpt --test262 test262 --list lists/core.list \
        --out out-1 --url-host 192.0.2.10 --kill 'doas kill' -- \
        doas jexec irix-system irix --enter -u tester -e DISPLAY=:0 \
        -e HOME=/var/tmp/conf-home /usr/pkg/bin/heliotrope -g 1100x820+40+40

On IRIX itself, the command is just `heliotrope -g 1100x820+40+40`.

testharness.js timeouts are multiplied by 3 for slow machines, and a
test262 test gets 30 s.

Acid2 and Acid3 are checked by eye, from a screenshot (`heliotrope -o`).
