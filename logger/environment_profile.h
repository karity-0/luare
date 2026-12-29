#pragma once
#include <cstdint>
#include <string>
#include <string_view>

struct EnvironmentProfile {
    std::uint64_t placeId=0,gameId=0,userId=0;
    std::string playerName="Player",jobId;
    bool executor=false;

    bool set(std::string_view key, std::string_view value);
};
