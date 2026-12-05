#include <stdlib.h>
#include <string.h>
#include "tinylib_hash.h"

struct node {
    char *key;
    int value;
    struct node *next;
};

struct tl_hash {
    size_t nbuckets;
    struct node **buckets;
};

static size_t hash_str(const char *s)
{
    size_t h = 5381;
    while (*s)
        h = h * 33 + (unsigned char)*s++;
    return h;
}

tl_hash *tl_hash_new(size_t buckets)
{
    tl_hash *h = malloc(sizeof *h);
    if (!h)
        return NULL;
    h->nbuckets = buckets ? buckets : 16;
    h->buckets = calloc(h->nbuckets, sizeof *h->buckets);
    if (!h->buckets) {
        free(h);
        return NULL;
    }
    return h;
}

int tl_hash_put(tl_hash *h, const char *key, int value)
{
    size_t i = hash_str(key) % h->nbuckets;
    struct node *n;

    for (n = h->buckets[i]; n; n = n->next) {
        if (strcmp(n->key, key) == 0) {
            n->value = value;
            return 0;
        }
    }
    n = malloc(sizeof *n);
    if (!n)
        return -1;
    n->key = strdup(key);
    n->value = value;
    n->next = h->buckets[i];
    h->buckets[i] = n;
    return 0;
}

int tl_hash_get(const tl_hash *h, const char *key, int *out)
{
    const struct node *n;

    for (n = h->buckets[hash_str(key) % h->nbuckets]; n; n = n->next) {
        if (strcmp(n->key, key) == 0) {
            *out = n->value;
            return 1;
        }
    }
    return 0;
}

void tl_hash_free(tl_hash *h)
{
    size_t i;

    for (i = 0; i < h->nbuckets; i++) {
        struct node *n = h->buckets[i];
        while (n) {
            struct node *next = n->next;
            free(n->key);
            free(n);
            n = next;
        }
    }
    free(h->buckets);
    free(h);
}
