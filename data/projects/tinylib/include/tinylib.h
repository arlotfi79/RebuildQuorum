#ifndef TINYLIB_H
#define TINYLIB_H

#include <stddef.h>
#include "tinylib_version.h"

/** Return the library version string. */
const char *tl_version(void);

/** Add two ints, saturating at INT_MAX and INT_MIN. */
int tl_add_sat(int a, int b);

/** Clamp v into the closed range between lo and hi. */
int tl_clamp(int v, int lo, int hi);

#endif
