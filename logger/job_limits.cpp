#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <iostream>

// Install before opening the source. The unnamed job has no inherited handles.
// Assignment persists until process exit even after our last handle closes.
bool installJobLimits() {
    HANDLE job=CreateJobObjectW(nullptr,nullptr);
    if(!job) {
        std::cerr<<"Cannot create logger job, Windows error "<<GetLastError()<<'\n';
        return false;
    }
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    auto& base=limits.BasicLimitInformation;
    base.LimitFlags=JOB_OBJECT_LIMIT_ACTIVE_PROCESS | JOB_OBJECT_LIMIT_PROCESS_MEMORY |
                    JOB_OBJECT_LIMIT_PROCESS_TIME | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION;
    base.ActiveProcessLimit=1;
    base.PerProcessUserTimeLimit.QuadPart=15LL*10000000;
    limits.ProcessMemoryLimit=256u*1024*1024;
    BOOL member=FALSE;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION actual{};
    bool ok=SetInformationJobObject(job,JobObjectExtendedLimitInformation,&limits,sizeof(limits)) &&
            AssignProcessToJobObject(job,GetCurrentProcess()) &&
            IsProcessInJob(GetCurrentProcess(),job,&member) && member &&
            QueryInformationJobObject(job,JobObjectExtendedLimitInformation,&actual,sizeof(actual),nullptr);
    if(!ok) {
        DWORD error=GetLastError();
        std::cerr<<"Cannot apply logger job limits, Windows error "<<error<<'\n';
    } else {
        const auto& effective=actual.BasicLimitInformation;
        ok=(effective.LimitFlags & base.LimitFlags)==base.LimitFlags &&
           effective.ActiveProcessLimit==base.ActiveProcessLimit &&
           effective.PerProcessUserTimeLimit.QuadPart==base.PerProcessUserTimeLimit.QuadPart &&
           actual.ProcessMemoryLimit==limits.ProcessMemoryLimit;
        if(!ok) std::cerr<<"Logger job limits not verified\n";
    }
    CloseHandle(job);
    return ok;
}
