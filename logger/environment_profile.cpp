#include "environment_profile.h"
#include <charconv>

bool EnvironmentProfile::set(std::string_view key, std::string_view value) {
    if(key=="--executor"){
        executor=value=="executor";
        return executor || value=="plain";
    }
    if(key=="--player-name" || key=="--job-id"){
        const bool player=key=="--player-name";
        if(value.size()>(player?32:128) || (player && value.empty()))return false;
        for(char c:value)
            if(!(c>='a' && c<='z') && !(c>='A' && c<='Z') && !(c>='0' && c<='9') &&
               c!='_' && (player || c!='-'))return false;
        (player?playerName:jobId)=value;
        return true;
    }
    auto& id=key=="--place-id"?placeId:key=="--game-id"?gameId:userId;
    auto result=std::from_chars(value.data(),value.data()+value.size(),id);
    return result.ec==std::errc() && result.ptr==value.data()+value.size() && id<(1ULL<<53);
}
