#include <stdio.h>
#include <limits.h>
#include "tinylib.h"
#include "tinylib_str.h"
#include "tinylib_hash.h"

static int failures;

#define CHECK(c) do { if (!(c)) { printf("FAIL: %s\n", #c); failures++; } } while (0)

int main(void)
{
    char buf[32] = "  hi  ";
    int v = 0;
    tl_hash *h = tl_hash_new(8);

    CHECK(tl_add_sat(INT_MAX, 1) == INT_MAX);
    CHECK(tl_add_sat(2, 3) == 5);
    CHECK(tl_clamp(10, 0, 5) == 5);
    CHECK(tl_clamp(3, 5, 0) == 3);
    tl_trim(buf);
    CHECK(tl_starts_with(buf, "hi"));
    tl_hash_put(h, "a", 7);
    CHECK(tl_hash_get(h, "a", &v) && v == 7);
    CHECK(!tl_hash_get(h, "b", &v));
    tl_hash_free(h);
    printf("%s\n", failures ? "tests failed" : "all tests passed");
    return failures != 0;
}
