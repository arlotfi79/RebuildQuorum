#ifndef TINYLIB_HASH_H
#define TINYLIB_HASH_H

#include <stddef.h>

typedef struct tl_hash tl_hash;

/** Create an empty table with the given number of buckets. */
tl_hash *tl_hash_new(size_t buckets);

/** Store an integer under key, replacing any earlier value. */
int tl_hash_put(tl_hash *h, const char *key, int value);

/** Look up key; returns 1 and fills *out when found, otherwise 0. */
int tl_hash_get(const tl_hash *h, const char *key, int *out);

/** Release the table and every key it owns. */
void tl_hash_free(tl_hash *h);

#endif
