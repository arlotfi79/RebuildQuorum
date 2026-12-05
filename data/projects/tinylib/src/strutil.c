#include <string.h>
#include "tinylib_str.h"

char *tl_trim(char *s)
{
    size_t len;
    char *start = s;

    while (*start == ' ' || *start == '\t')
        start++;
    len = strlen(start);
    while (len > 0 && (start[len - 1] == ' ' || start[len - 1] == '\t'))
        len--;
    memmove(s, start, len);
    s[len] = '\0';
    return s;
}

int tl_starts_with(const char *s, const char *prefix)
{
    return strncmp(s, prefix, strlen(prefix)) == 0;
}

size_t tl_copy(char *dst, const char *src, size_t n)
{
    size_t len = strlen(src);

    if (n == 0)
        return len;
    if (len >= n)
        len = n - 1;
    memcpy(dst, src, len);
    dst[len] = '\0';
    return len;
}
