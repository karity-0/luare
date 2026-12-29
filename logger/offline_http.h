#pragma once
#include <iosfwd>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

class OfflineHttp {
    std::unordered_map<std::string, std::string> responses;
    std::vector<std::string> requested;
    bool clipped = false;
public:
    bool readFrame(std::istream& in);
    const std::string* lookup(std::string_view op, const std::string& url);
    void markClipped() { clipped = true; }
    bool wasClipped() const { return clipped; }
    const auto& urls() const { return requested; }
};
