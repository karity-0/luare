#include "offline_http.h"
#include <algorithm>
#include <cstdint>
#include <istream>
#include <utility>

bool OfflineHttp::readFrame(std::istream& in) {
    constexpr std::size_t MiB = 1024 * 1024;
    // Little-endian lengths, followed by the ordinary source stream.
    auto size=[&](){
        unsigned char b[4];
        if(!in.read(reinterpret_cast<char*>(b),4))return UINT32_MAX;
        return uint32_t(b[0]) | uint32_t(b[1])<<8 | uint32_t(b[2])<<16 | uint32_t(b[3])<<24;
    };
    auto count=size();
    if(count>32)return false;
    size_t remaining=4*MiB;
    for(unsigned i=0;i<count;i++){
        auto n=size(),m=size();
        if(!n || n>2048 || m>MiB || m>remaining)return false;
        remaining-=m;
        std::string key(n,'\0'),body(m,'\0');
        if(!in.read(key.data(),n) || !in.read(body.data(),m) ||
           !responses.emplace(std::move(key),std::move(body)).second)return false;
    }
    return true;
}

const std::string* OfflineHttp::lookup(std::string_view op, const std::string& url) {
    if(!url.empty() && std::find(requested.begin(), requested.end(), url)==requested.end()){
        if(requested.size()<64)requested.push_back(url);
        else clipped=true;
    }
    if(op=="HttpPost" || op=="HttpPostAsync")return nullptr;
    auto found=responses.find(url);
    return found==responses.end() ? nullptr : &found->second;
}
