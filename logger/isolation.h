#pragma once
#if !defined(__linux__) || !defined(__x86_64__) || defined(__ILP32__)
#error "Requires Linux x86-64"
#endif
#include <linux/filter.h>
#include <linux/capability.h>
#include <linux/landlock.h>
#include <fcntl.h>
#include <signal.h>
#include <grp.h>
#include <linux/seccomp.h>
#include <linux/audit.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <sys/stat.h>
#include <sys/mman.h>
#include <unistd.h>
#include <cerrno>
#include <cstddef>

// ABI 3 covers every filesystem operation through TRUNCATE (bits 0..14).
// With no path exceptions this ruleset grants no new filesystem access.
inline bool restrictLoggerFiles(){
    long abi=syscall(SYS_landlock_create_ruleset,nullptr,0,LANDLOCK_CREATE_RULESET_VERSION);
    if(abi<3)return false;
    landlock_ruleset_attr policy{};
    policy.handled_access_fs=(1ULL<<(abi>=5?16:15))-1;
    int fd=int(syscall(SYS_landlock_create_ruleset,&policy,sizeof(policy),0));
    if(fd<0)return false;
    bool applied=syscall(SYS_landlock_restrict_self,fd,0)==0;
    if(close(fd)!=0 || !applied)return false;
    int check=open("/",O_RDONLY|O_DIRECTORY|O_CLOEXEC);
    if(check>=0){close(check);return false;}
    return errno==EACCES;
}

// Only a dedicated pipe pair is shared with the parent. No paths are opened
// after entering the filter, even when the compiler rejects its input.
inline bool isolateLogger(bool pooledRetry=false, bool longCompute=false){
    // Initialize the C++ unwinder before locking down the single thread.
    try { throw 1; } catch(int) {}
    struct stat a{}, b{};
    if(fstat(0,&a)||fstat(1,&b)||!S_ISFIFO(a.st_mode)||!S_ISFIFO(b.st_mode)||
       syscall(SYS_close_range,2u,~0u,0u)!=0)return false;
    const pid_t supervisor=getppid();
    if(supervisor<=1)return false;
    if(geteuid()==0 && (setgroups(0,nullptr) || setresgid(65534,65534,65534) ||
                         setresuid(65534,65534,65534)))return false;
    __user_cap_header_struct header{_LINUX_CAPABILITY_VERSION_3,0};
    __user_cap_data_struct caps[2]{};
    if(syscall(SYS_capset,&header,caps) || prctl(PR_SET_DUMPABLE,0L) ||
       prctl(PR_SET_NO_NEW_PRIVS,1L,0L,0L,0L) ||
       prctl(PR_SET_PDEATHSIG,SIGKILL) || getppid()!=supervisor ||
       !restrictLoggerFiles())return false;
    auto limit=[](int kind,rlim_t n){
        rlimit l{n,n};
        return setrlimit(static_cast<__rlimit_resource_t>(kind),&l)==0;
    };
    if(!limit(RLIMIT_AS,256ul<<20)||!limit(RLIMIT_CPU,longCompute && pooledRetry ? 92 : pooledRetry ? 22 : 12)||!limit(RLIMIT_CORE,0)||
       !limit(RLIMIT_FSIZE,0)||!limit(RLIMIT_NOFILE,2)||!limit(RLIMIT_NPROC,0))return false;
    constexpr unsigned deny=SECCOMP_RET_ERRNO|EPERM;
#define LOAD_FIELD(field) BPF_STMT(BPF_LD|BPF_W|BPF_ABS,offsetof(seccomp_data,field))
#define MATCH(n,skip) BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K,(n),0,(skip))
#define RESULT(v) BPF_STMT(BPF_RET|BPF_K,(v))
#define PERMIT(n) MATCH(SYS_##n,1), RESULT(SECCOMP_RET_ALLOW)
#define PIPE_ONLY(n,fd) MATCH(SYS_##n,4), LOAD_FIELD(args[0]), MATCH(fd,1), RESULT(SECCOMP_RET_ALLOW), RESULT(deny)
    sock_filter rules[]={
        LOAD_FIELD(arch), BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K,AUDIT_ARCH_X86_64,1,0),RESULT(SECCOMP_RET_KILL_PROCESS),
        LOAD_FIELD(nr),
        PIPE_ONLY(read,0), PIPE_ONLY(write,1), PIPE_ONLY(writev,1),
        PERMIT(exit),PERMIT(exit_group),PERMIT(brk),PERMIT(munmap),
        PERMIT(clock_gettime),PERMIT(gettimeofday),PERMIT(getrandom),
        MATCH(SYS_mmap,6),LOAD_FIELD(args[3]),MATCH(MAP_ANONYMOUS|MAP_PRIVATE,3),
        LOAD_FIELD(args[2]),MATCH(PROT_READ|PROT_WRITE,1),RESULT(SECCOMP_RET_ALLOW),RESULT(deny),
        RESULT(deny)
    };
#undef PIPE_ONLY
#undef PERMIT
#undef RESULT
#undef MATCH
#undef LOAD_FIELD
    sock_fprog prog{static_cast<unsigned short>(sizeof(rules)/sizeof(*rules)),rules};
    if(syscall(SYS_seccomp,SECCOMP_SET_MODE_FILTER,SECCOMP_FILTER_FLAG_TSYNC,&prog)!=0)return false;
    // Invalid / side-effect-free arguments distinguish EPERM from ENOENT,
    // EBADF or EINVAL without performing a real connection or launching code.
    auto blocked=[](long n){
        errno=0;
        return syscall(n,-1L,0L,-1L,0L,0L,0L)==-1 && errno==EPERM;
    };
    constexpr char ready[]="luaRE-isolated-v2\n";
    return blocked(SYS_openat)&&blocked(SYS_socket)&&blocked(SYS_connect)&&
           blocked(SYS_execve)&&blocked(SYS_unshare)&&blocked(SYS_ptrace)&&
           blocked(SYS_write)&&blocked(SYS_read)&&blocked(SYS_mprotect)&&blocked(SYS_getpid)&&
           write(STDOUT_FILENO,ready,sizeof(ready)-1)==ssize_t(sizeof(ready)-1);
}
