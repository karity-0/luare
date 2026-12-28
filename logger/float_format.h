#pragma once
#include <cstdint>
#include <cstdio>
#include <cstring>

// The Windows CRT distinguishes indefinite and signaling NaNs in e/E/f/g/G.
// Inspect the bits before any arithmetic can quiet a signaling value. The
// format here has already passed Luau's scanformat (width <= 99).
static void loggerFormatFloat(char* out, size_t capacity, const char* form, double value)
{
    uint64_t bits;
    static_assert(sizeof(bits) == sizeof(value));
    std::memcpy(&bits, &value, sizeof(bits));
    const bool indefinite = bits == UINT64_C(0xfff8000000000000);
    const bool signaling = (bits & UINT64_C(0x7ff8000000000000)) == UINT64_C(0x7ff0000000000000) &&
        (bits & UINT64_C(0x0007ffffffffffff)) != 0;
    if ((bits & UINT64_C(0x7ff0000000000000)) != UINT64_C(0x7ff0000000000000))
    {
        std::snprintf(out, capacity, form, value);
        return;
    }

    const char* p = form + 1;
    while (*p && std::strchr("-+ #0", *p))
        ++p;
    int width = 0;
    while (*p >= '0' && *p <= '9')
        width = width * 10 + (*p++ - '0');
    const char indicator = form[std::strlen(form)-1];
    const bool upper = indicator == 'E' || indicator == 'G';
    const bool infinity = (bits & UINT64_C(0x000fffffffffffff)) == 0;
    const char* kind = infinity ? (upper ? "INF" : "inf") :
                       indefinite ? (upper ? "NAN(IND)" : "nan(ind)") :
                       signaling ? (upper ? "NAN(SNAN)" : "nan(snan)") : (upper ? "NAN" : "nan");
    const char* sign = (bits >> 63) ? "-" : std::strchr(form, '+') ? "+" : std::strchr(form, ' ') ? " " : "";
    // For alternate e/f notation at precision zero, the CRT inserts a
    // decimal point after the first raw character, before sign padding.
    bool point = std::strchr(form, '#') && indicator != 'g' && indicator != 'G' && *p == '.';
    if (point)
    {
        ++p;
        while (*p == '0')
            ++p;
        point = *p == indicator;
    }
    char text[16];
    if (point && (bits >> 63))
        std::snprintf(text, sizeof(text), "-.%s", kind);
    else if (point)
        std::snprintf(text, sizeof(text), "%s%c.%s", sign, *kind, kind + 1);
    else
        std::snprintf(text, sizeof(text), "%s%s", sign, kind);
    std::snprintf(out, capacity, std::strchr(form, '-') ? "%-*s" : "%*s", width, text);
}
