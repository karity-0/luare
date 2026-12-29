#include "isolation.h"

extern "C" bool enter() { return isolateLogger(); }
