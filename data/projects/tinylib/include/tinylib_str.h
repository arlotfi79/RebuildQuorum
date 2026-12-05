#ifndef TINYLIB_STR_H
#define TINYLIB_STR_H

#include <stddef.h>

/** Strip leading and trailing blanks in place; returns its argument. */
char *tl_trim(char *s);

/** Return 1 when s begins with prefix, otherwise 0. */
int tl_starts_with(const char *s, const char *prefix);

/** Copy at most n-1 bytes of src into dst and always terminate it. */
size_t tl_copy(char *dst, const char *src, size_t n);

#endif
