#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <bcrypt.h>
#include <string_view>

// Compute ordinary content digests through Windows CNG. No key material.
bool systemDigest(std::string_view name,const unsigned char* data,unsigned long size,
                  unsigned char* output,unsigned long length){
    const wchar_t* algorithm=name=="Md5"?BCRYPT_MD5_ALGORITHM:
        name=="Sha1"?BCRYPT_SHA1_ALGORITHM:name=="Sha256"?BCRYPT_SHA256_ALGORITHM:nullptr;
    if(!algorithm)return false;
    BCRYPT_ALG_HANDLE provider=nullptr;
    if(BCryptOpenAlgorithmProvider(&provider,algorithm,nullptr,0)<0)return false;
    BCRYPT_HASH_HANDLE hash=nullptr;
    bool ok=BCryptCreateHash(provider,&hash,nullptr,0,nullptr,0,0)>=0;
    if(ok && size)ok=BCryptHashData(hash,const_cast<unsigned char*>(data),size,0)>=0;
    if(ok)ok=BCryptFinishHash(hash,output,length,0)>=0;
    if(hash)BCryptDestroyHash(hash);
    BCryptCloseAlgorithmProvider(provider,0);
    return ok;
}
