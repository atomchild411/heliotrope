/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2026 atomchild411
 *
 * The licence's full text is in LICENSE.
 */

/*
 * The About page. Everything on it that depends on the installation comes
 * from the documentation directory next to the program,
 * PREFIX/share/doc/heliotrope, when it is there:
 *
 *   RELEASE    the release, on its first line (the tardist writes it)
 *   NEWS       what is new in it: "- " starts an item, other lines go on it
 *   PACKAGES   the components: a name line, then indented lines for the
 *              pkgsrc path, the licence and the home page
 *   licences/NAME/   each component's licence texts
 *   README, SOURCE   linked as they are
 *
 * A heliotrope built some other way (from pkgsrc, or by hand) has none of
 * these, and the page says only what the program itself knows.
 */

#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <sys/utsname.h>

#include "heliotrope.h"
#include "about.h"

static const char style[] =
    "body{font-family:sans-serif;margin:2em 3em;max-width:52em;line-height:1.35}"
    "h1{color:#6a3d9a;margin-bottom:0}h2{color:#6a3d9a;font-size:1.15em;margin-top:1.6em}"
    ".sub{color:#555;margin-top:.2em}table{border-collapse:collapse;font-size:.9em}"
    "td,th{text-align:left;vertical-align:top;padding:.15em .8em .15em 0}"
    "th{border-bottom:1px solid #aaa}td a{margin-right:.5em}td{overflow-wrap:anywhere}td:first-child{white-space:nowrap}"
    "a{color:#4b2c8f;text-decoration:underline}";

/* The program's own directory: argv[0] as given, or found on PATH. */
static char *program_dir(App *app)
{
    char *path, *real, *dir = NULL;
    char buf[PATH_MAX];

    if (!app->argv0)
        return NULL;
    path = strchr(app->argv0, '/') ? g_strdup(app->argv0) : g_find_program_in_path(app->argv0);
    if (!path)
        return NULL;
    real = realpath(path, buf);
    if (real)
        dir = g_path_get_dirname(real);
    g_free(path);
    return dir;
}

/* PREFIX/share/doc/heliotrope for a program in PREFIX/bin (or a level
 * deeper, PREFIX/libexec/heliotrope), if it is a directory. */
static char *doc_dir(App *app)
{
    char *dir = program_dir(app), *up, *doc = NULL;
    int i;

    for (i = 0; dir && i < 2 && !doc; i++) {
        up = g_path_get_dirname(dir);
        doc = g_build_filename(up, "share", "doc", "heliotrope", NULL);
        if (!g_file_test(doc, G_FILE_TEST_IS_DIR)) {
            g_free(doc);
            doc = NULL;
        }
        g_free(dir);
        dir = up;
    }
    g_free(dir);
    return doc;
}

static char *read_doc(const char *doc, const char *name)
{
    char *path, *text = NULL;

    if (!doc)
        return NULL;
    path = g_build_filename(doc, name, NULL);
    if (!g_file_get_contents(path, &text, NULL, NULL))
        text = NULL;
    g_free(path);
    return text;
}

static void put_escaped(GString *s, const char *text)
{
    char *e = g_markup_escape_text(text, -1);
    g_string_append(s, e);
    g_free(e);
}

/* A link to a file the base URI points into: names are relative, and
 * escaped for a URI and then for HTML. */
static void put_link(GString *s, const char *rel, const char *label)
{
    char *uri = g_uri_escape_string(rel, "/", FALSE);
    g_string_append(s, "<a href=\"");
    put_escaped(s, uri);
    g_string_append(s, "\">");
    put_escaped(s, label);
    g_string_append(s, "</a>");
    g_free(uri);
}

static void put_news(GString *s, const char *news)
{
    char **lines = g_strsplit(news, "\n", -1);
    gboolean in_item = FALSE;
    int i;

    g_string_append(s, "<h2>What's new</h2><ul>");
    for (i = 0; lines[i]; i++) {
        char *l = g_strstrip(lines[i]);
        if (!*l)
            continue;
        if (l[0] == '-' && l[1] == ' ') {
            g_string_append(s, in_item ? "</li><li>" : "<li>");
            in_item = TRUE;
            l += 2;
        } else if (!in_item) {
            g_string_append(s, "<li>");
            in_item = TRUE;
        } else {
            g_string_append_c(s, ' ');
        }
        put_escaped(s, l);
    }
    g_string_append(s, in_item ? "</li></ul>" : "</ul>");
    g_strfreev(lines);
}

static gint cmp_names(gconstpointer a, gconstpointer b)
{
    /* g_ptr_array_sort passes pointers to the elements */
    return strcmp(*(char *const *)a, *(char *const *)b);
}

/* One component's licence cell: links to its licence texts if the tardist
 * carried them, the licence's name otherwise. */
static void put_licence(GString *s, const char *doc, const char *name, const char *licence)
{
    char *dir = g_build_filename(doc, "licences", name, NULL);
    GDir *d = g_dir_open(dir, 0, NULL);
    GPtrArray *files = g_ptr_array_new_with_free_func(g_free);
    const char *f;
    guint i;
    gboolean named = licence && *licence && strncmp(licence, "see ", 4) != 0;

    if (named)
        put_escaped(s, licence);
    if (d) {
        while ((f = g_dir_read_name(d)))
            g_ptr_array_add(files, g_strdup(f));
        g_dir_close(d);
        g_ptr_array_sort(files, cmp_names);
    }
    for (i = 0; i < files->len; i++) {
        char *rel = g_build_filename("licences", name, (char *)g_ptr_array_index(files, i), NULL);
        g_string_append(s, i ? " " : named ? "<br>" : "");
        put_link(s, rel, g_ptr_array_index(files, i));
        g_free(rel);
    }
    g_ptr_array_free(files, TRUE);
    g_free(dir);
}

/* A home page, shown without its scheme or a trailing slash. */
static void put_home(GString *s, const char *home)
{
    char *shown;
    size_t n;

    if (!home || !g_str_has_prefix(home, "http")) {
        put_escaped(s, home && *home ? home : "");
        return;
    }
    shown = g_strdup(strstr(home, "://") ? strstr(home, "://") + 3 : home);
    n = strlen(shown);
    if (n > 1 && shown[n - 1] == '/')
        shown[n - 1] = '\0';
    g_string_append(s, "<a href=\"");
    put_escaped(s, home);
    g_string_append(s, "\">");
    put_escaped(s, shown);
    g_string_append(s, "</a>");
    g_free(shown);
}

static void put_components(GString *s, const char *doc, const char *packages)
{
    char **lines = g_strsplit(packages, "\n", -1), *field[3];
    const char *name = NULL;
    int i, nf = 0, count = 0;
    GString *rows = g_string_new(NULL);

    /* the header runs to the first blank line */
    for (i = 0; lines[i] && *lines[i]; i++)
        ;
    for (; ; i++) {
        char *l = lines[i];
        gboolean indented = l && (*l == ' ' || *l == '\t');
        if (name && (!l || !indented)) {
            g_string_append(rows, "<tr><td>");
            put_escaped(rows, name);
            g_string_append(rows, "</td><td>");
            put_licence(rows, doc, name, nf > 1 ? field[1] : NULL);
            g_string_append(rows, "</td><td>");
            put_home(rows, nf > 2 ? field[2] : NULL);
            g_string_append(rows, "</td></tr>");
            name = NULL;
            count++;
        }
        if (!l)
            break;
        if (!*g_strstrip(l))
            continue;
        if (!indented) {
            name = l;
            nf = 0;
        } else if (name && nf < 3) {
            field[nf++] = l;
        }
    }
    g_string_append_printf(s, "<h2>Components</h2><p>Heliotrope is built from these %d components. "
        "Each one's licence is linked beside it.</p>"
        "<table><tr><th>Component</th><th>Licence</th><th>Home page</th></tr>", count);
    g_string_append_len(s, rows->str, rows->len);
    g_string_append(s, "</table>");
    g_string_free(rows, TRUE);
    g_strfreev(lines);
}

char *about_page(App *app, char **base)
{
    GString *s = g_string_new(NULL);
    char *doc = doc_dir(app);
    char *release = read_doc(doc, "RELEASE"), *news = read_doc(doc, "NEWS");
    char *packages = read_doc(doc, "PACKAGES");
    struct utsname un;

    g_string_append_printf(s, "<html><head><title>About Heliotrope</title><style>%s</style></head><body>",
        style);
    g_string_append(s, "<h1>Heliotrope");
    if (release && *g_strstrip(release)) {
        char *nl = strchr(release, '\n');
        if (nl)
            *nl = '\0';
        g_string_append_c(s, ' ');
        put_escaped(s, release);
    }
    g_string_append_printf(s, "</h1><p class=sub>A small web browser for IRIX, on WPE WebKit %u.%u.%u</p>",
        webkit_get_major_version(), webkit_get_minor_version(), webkit_get_micro_version());

    /* what a bug report wants to know */
    g_string_append(s, "<p>");
    if (uname(&un) == 0) {
        g_string_append(s, "Running on ");
        put_escaped(s, un.sysname);
        g_string_append_c(s, ' ');
        put_escaped(s, un.release);
        g_string_append_c(s, ' ');
        put_escaped(s, un.machine);
        g_string_append(s, ". ");
    }
    g_string_append(s, app->present
        ? "Pages are drawn with IRIX OpenGL through irix-egl-gles and presented into the window.</p>"
        : "Frames are copied into the window through shared memory.</p>");

    if (news && *news)
        put_news(s, news);

    g_string_append(s, "<h2>Keys</h2><p>Ctrl+T new tab, Ctrl+W close it, Ctrl+PgUp/PgDn between tabs; "
        "Ctrl+N new window; Ctrl+L an address; Ctrl+F find; Ctrl+S save the page; "
        "the right mouse button for a link's menu; the middle button opens a link in a new tab.</p>");

    if (packages)
        put_components(s, doc, packages);
    if (doc) {
        char *readme = g_build_filename(doc, "README", NULL), *source = g_build_filename(doc, "SOURCE", NULL);
        gboolean r = g_file_test(readme, G_FILE_TEST_EXISTS), so = g_file_test(source, G_FILE_TEST_EXISTS);
        if (r || so) {
            g_string_append(s, "<h2>More</h2><p>");
            if (r)
                put_link(s, "README", "README");
            if (r && so)
                g_string_append(s, " &middot; ");
            if (so)
                put_link(s, "SOURCE", "Where the source of all of it is");
            g_string_append(s, "</p>");
        }
        g_free(readme);
        g_free(source);
    }
    g_string_append(s, "<p><a href=\"https://github.com/atomchild411/heliotrope\">"
        "github.com/atomchild411/heliotrope</a>: source, releases and issues.</p></body></html>");

    *base = doc ? g_strconcat("file://", doc, "/", NULL) : NULL;
    g_free(release);
    g_free(news);
    g_free(packages);
    g_free(doc);
    return g_string_free(s, FALSE);
}
