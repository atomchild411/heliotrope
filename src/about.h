/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2026 atomchild411
 *
 * The licence's full text is in LICENSE.
 */

/*
 * The About page: the release, what is new in it, the system and how pages
 * are drawn, the keys, and the components heliotrope was built with.
 */

#ifndef HELIOTROPE_ABOUT_H
#define HELIOTROPE_ABOUT_H

#include "heliotrope.h"

/* The page's HTML, and in *base the file: URI its links are relative to
 * (NULL when there is no documentation directory). g_free() both. */
char *about_page(App *app, char **base);

#endif
