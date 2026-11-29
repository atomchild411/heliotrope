# Heliotrope

A small web browser for SGI IRIX 6.5 (n32, MIPS IV), built on WPE WebKit 2.52.6.

![Heliotrope on Slashdot, on IRIX 6.5.30 with 4Dwm, on an Octane2 with VPro graphics](docs/heliotrope-slashdot.png)

*Heliotrope on Slashdot, IRIX 6.5.30 on an (emulated) Octane2 with VPro graphics.*

It renders with Cairo and runs JavaScript in WebKit's interpreter, with CSS
selector matching compiled to native MIPS code. On SGI graphics, pages are
drawn with IRIX's own OpenGL through
irix-egl-gles; elsewhere, frames are copied into the window through shared
memory. It has tabs, windows, menus, a context menu, downloads, the X
clipboard, find in page, and per-site JavaScript settings.

## Installing

**The tardist** (no pkgsrc needed): download `heliotrope-2026.12.01.tardist`
from the [latest release](https://github.com/atomchild411/heliotrope/releases/latest),
then as root:

    inst -f heliotrope-2026.12.01.tardist

or open it in Software Manager. It installs everything it needs into
`/opt/heliotrope` (about 200 MB, plus 115 MB of optional Chinese, Japanese and
Korean fonts) and doesn't touch `/usr/pkg`. Start it with

    /opt/heliotrope/bin/heliotrope [URL]

It needs IRIX 6.5.22 or later, a MIPS IV CPU (R5000, R8000, R10000, R12000,
R14000, R16000) and an X display. Plan on 512 MB of memory for one window and
1 GB for several; each window and tab runs its own WebKit process.

**With pkgsrc** (the IRIX pkgsrc at pkgsrc.clangker.dev):

    pkgin install wpewebkit-heliotrope

## What's new in 2026.12.01

- No more VPro kernel panics from running out of graphics memory (#22).
- Pages redraw properly after a window is resized, with no stray text in side
  panels (#10).
- The mouse wheel scrolls a line per click, not four pages.
- CSS selector matching is compiled to native code (WebKit's selector JIT,
  ported to MIPS).
- A finer clock on machines with a 64-bit cycle counter (Octane, Origin, Fuel,
  Tezro).
- Script-built page content (Slashdot's side panel, DuckDuckGo's menu) renders
  as pages, not raw HTML.

The [release notes](https://github.com/atomchild411/heliotrope/releases/tag/tardist-2026.12.01)
have the details.

## Testing on real hardware

Heliotrope has mostly been tested on emulated Octane2 machines (VPro V8 and V12)
and other IRIX 6.5 systems.
Reports from real SGI hardware are very welcome, good or bad.

Things worth trying: a few everyday sites (Wikipedia, Slashdot, Reddit,
Hacker News), several windows at once, resizing a window while a page loads,
scrolling with the wheel and the keyboard, and leaving it open for a while.

Known problems (all are in the [issues](https://github.com/atomchild411/heliotrope/issues)):

- Tabs after the first don't load on SGI graphics (#5): open new windows
  (Ctrl+N) instead, or start with
  `HELIOTROPE_CHILD_PRELOAD=/opt/heliotrope/lib/libiegl.so.1`.
- Resizing takes a while to redraw (#15).
- On VPro, a window taller than the screen can't be drawn (#23).

To report a problem, [open an issue](https://github.com/atomchild411/heliotrope/issues/new)
with:

- the machine, CPU, memory and IRIX version (`uname -R`, `hinv`);
- the graphics board: `/usr/gfx/gfxinfo -v`;
- the page and what you did;
- heliotrope's output, started from a shell, with `IRIX_EGL_DEBUG=1` set to
  include the graphics library's choices;
- if IRIX panicked, `/var/adm/crash/analysis.N`.

## Source

- `src/` -- the browser, in C, one module per part (`make` builds it; the
  Makefile's top says how to point it elsewhere):
  - `heliotrope.h` -- the shared types: `App` (the browser's whole state,
    every function's first argument), `Tab`, `MenuItem`, layout constants.
  - `main.c` -- start-up: options, WebKit's network session and settings,
    the environment for WebKit's processes, the main loop.
  - `window.c` -- the X window (visual, colours, fonts, cursors) and the
    geometry of its parts.
  - `draw.c` -- the toolbar, address field and status line.
  - `frames.c` -- WebKit's frames into the window (shared memory or
    present mode), `-o` screenshots.
  - `page.c` -- loads, titles, status messages, `-T` tours, find in page.
  - `field.c` -- the address field and its prompts (address, Save as, Find).
  - `events.c` -- X events and keyboard shortcuts.
  - `tabs.c` -- WebKit views as tabs, the tab strip, new windows.
  - `menus.c` -- the menu bar, popups, the context menu, and `do_action()`
    for every menu choice.
  - `sites.c`, `clipboard.c`, `downloads.c`, `bytecode.c` -- per-site
    choices, the X clipboard, downloads, compiled JavaScript on disk.

  Each `.c` has a header of the same name declaring what other modules may
  call; everything else in it is `static`.
- `wpe/patches/` -- the WebKit changes (apply to wpewebkit-2.52.6 in order):
  the IRIX port, big-endian fixes (TextureMapper colours, CompactVariant, the
  fast HTML parser's 16-bit text scan, `Uint8Array.fromHex`), memory and speed
  work, and the MIPS MacroAssembler for the CSS selector JIT (0024).
- `wpe/*.sh` -- the spike build: configure, build (ninja -j5), and package as
  an IRIX binary package (`wpewebkit-heliotrope`). Paths still point at the
  workspace's `scratch/wpe`; a pkgsrc `www/wpewebkit` recipe will replace them.
- `tools/` -- IRIX diagnostics used for the memory work: `pmapsgi` (resident
  and private KB per mapping, PIOCMAP_SGI), `mtrace.c` (an `_RLDN32_LIST`
  preload that logs large allocations with callers), `heapscan`, `pagedump`.

Build dependencies come from our pkgsrc fork (`www/wpewebkit-heliotrope`,
`graphics/irix-egl-gles`) and the IRIX LLVM toolchain
(https://github.com/atomchild411/llvm-project, branch `iris/main`).
