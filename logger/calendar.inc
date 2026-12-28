// Gregorian dates use integer milliseconds, including dates before 1970.
using Stamp=long long;
constexpr Stamp dayMs=86400000;
struct Calendar {int year=1970,month=1,day=1,h=0,m=0,s=0,ms=0;};
Stamp yearStart(int year){
    Stamp y=year-1;
    return 365*y+y/4-y/100+y/400-719162;
}
int monthDays(int year,int month){
    static const int lengths[]={31,28,31,30,31,30,31,31,30,31,30,31};
    return lengths[month-1]+(month==2 && yearStart(year+1)-yearStart(year)==366);
}
Stamp utcStamp(Calendar c){
    auto days=yearStart(c.year)+c.day-1;
    for(int i=1;i<c.month;i++)days+=monthDays(c.year,i);
    return days*dayMs+3600000LL*c.h+60000LL*c.m+1000LL*c.s+c.ms;
}
bool inRange(Stamp t){return t>=yearStart(1400)*dayMs && t<yearStart(10000)*dayMs;}
Calendar splitDate(lua_State* L,Stamp t,bool local){
    int rest=int((t%dayMs+dayMs)%dayMs);
    if(local){
        std::time_t seconds=std::time_t((t-rest)/1000+rest/1000);
        std::tm tm{};
#ifdef _WIN32
        if(localtime_s(&tm,&seconds)!=0){
            // CRT localtime has a narrower year range than DateTime.
            // Use the system standard offset when no DST data is available.
            _tzset();
            long west=0;
            if(_get_timezone(&west))luaL_error(L,"local date outside platform range");
            Stamp shifted=t-Stamp(west)*1000;
            if(!inRange(shifted))engineError(L,shifted<0?
                "Below the min DateTime supported: 1400-01-01T00:00:00Z":
                "Over the max DateTime supported: 9999-12-31T23:59:59Z");
            return splitDate(L,shifted,false);
        }
#else
        if(!localtime_r(&seconds,&tm))luaL_error(L,"local date outside platform range");
#endif
        if(tm.tm_year+1900>9999)engineError(L,"Over the max DateTime supported: 9999-12-31T23:59:59Z");
        if(tm.tm_year+1900<1400)engineError(L,"Below the min DateTime supported: 1400-01-01T00:00:00Z");
        return {tm.tm_year+1900,tm.tm_mon+1,tm.tm_mday,tm.tm_hour,tm.tm_min,tm.tm_sec,rest%1000};
    }
    Stamp day=(t-rest)/dayMs;
    int lo=1,hi=10000;
    while(lo+1<hi){int y=(lo+hi)/2;if(yearStart(y)<=day)lo=y;else hi=y;}
    day-=yearStart(lo);
    int month=1;
    while(month<12 && day>=monthDays(lo,month)){day-=monthDays(lo,month);month++;}
    return {lo,month,int(day+1),rest/3600000,rest/60000%60,rest/1000%60,rest%1000};
}
bool isoParse(string_view input,Stamp& t){
    while(!input.empty() && input.front()==' ')input.remove_prefix(1);
    while(!input.empty() && input.back()==' ')input.remove_suffix(1);
    size_t pos=0;
    auto take=[&](char c){if(pos>=input.size() || input[pos]!=c)return false;pos++;return true;};
    auto digits=[&](int n){
        int val=0;
        while(n--){if(pos>=input.size() || input[pos]<'0' || input[pos]>'9')return -1;val=val*10+(input[pos++]-'0');}
        return val;
    };
    Calendar c;
    // Missing trailing components use the Calendar defaults. Studio skips
    // a separator between fields, then reads two digits per component.
    c.year=digits(4);if(c.year<1400)return false;
    auto component=[&](int& field){
        if(pos==input.size())return true;
        ++pos;
        if(pos==input.size())return true;
        field=digits(2);
        return field>=0;
    };
    if(!component(c.month) || c.month<1 || c.month>12 ||
       !component(c.day) || c.day<1 || c.day>monthDays(c.year,c.month))return false;
    // The same fixed-width rule applies to all three clock fields. Only
    // after the seconds can a sign introduce a time zone.
    if(!component(c.h) || !component(c.m) || !component(c.s))return false;
    if(take('.')){
        for(int scale=100;pos<input.size() && input[pos]>='0' && input[pos]<='9';scale/=10)
            c.ms+=digits(1)*scale;
    }
    // An alphabetic zone label may precede the actual signed offset.
    while(pos<input.size()){
        char ch=input[pos];
        if(ch!=' ' && !(ch>='a' && ch<='z') && !(ch>='A' && ch<='Z'))break;
        ++pos;
    }
    int offset=0;
    if(pos<input.size()){
        int sign=take('+')?1:take('-')?-1:0;
        if(!sign)return false;
        // Offset fields are duration components, with a range check on the
        // total. Bound each accumulation even for very long digit strings.
        auto offsetField=[&](){
            size_t first=pos;
            int value=0;
            while(pos<input.size() && input[pos]>='0' && input[pos]<='9'){
                value=value*10+digits(1);
                if(value>14*3600)return -1;
            }
            return pos==first?-1:value;
        };
        int h=sign<0 && pos==input.size()?0:offsetField(),m=0,s=0;
        if((take(':') || take('.')) && pos<input.size())m=offsetField();
        if((take(':') || take('.')) && pos<input.size())s=offsetField();
        if(h<0 || m<0 || s<0 || pos!=input.size())return false;
        offset=sign*(h*3600+m*60+s);
        if(offset < -12*3600 || offset > 14*3600)return false;
    }
    t=utcStamp(c)-1000LL*offset;
    return inRange(t);
}
int dateNew(lua_State* L,const string& fn){
    Engine v{Date};
    if(fn=="now"){
        auto& sessionData=session(L);
#ifdef LOGGER_ISOLATED
        v.ms=sessionData.timestampMs();
#else
        if(!sessionData.wallStart)sessionData.wallStart=std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch()).count();
        v.ms=sessionData.wallStart+Stamp(sessionData.now*1000);
#endif
    }else if(fn=="fromIsoDate"){
        if(lua_type(L,1)!=LUA_TSTRING || !isoParse(bytes(L,1),v.ms)){lua_pushnil(L);return 1;}
    }else if(fn=="fromUnixTimestamp" || fn=="fromUnixTimestampMillis"){
        const bool seconds=fn=="fromUnixTimestamp";
        double t=std::trunc(lua_gettop(L)?luaL_checknumber(L,1):0)*(seconds?1000:1);
        if(!std::isfinite(t) || t<yearStart(1400)*dayMs || t>=yearStart(10000)*dayMs)
            engineError(L,seconds?
                "Error interpreting timestamp as a precise point in time. Fields out of range. UnixTimestamp should be between -17987443200 and 253402300799.":
                "Error interpreting timestampMillis as a precise point in time. Fields out of range. UnixTimestampMillis should be between -17987443200000 and 253402300799999.");
        v.ms=Stamp(t);
    }else{
        auto field=[&](int i,int def,double scale=1.0){
            if(i>lua_gettop(L))return def;
            double x=std::trunc(luaL_checknumber(L,i))*scale;
            return x>=INT_MIN && x<=INT_MAX?int(x):INT_MIN;
        };
        Calendar c{int(uint16_t(field(1,1970))),int(uint16_t(field(2,1))),int(uint16_t(field(3,1)))};
        int h=field(4,0),m=field(5,0),seconds=field(6,0);
        Stamp micros=field(7,0,1000);
        if(c.year<1400 || c.year>10000 || c.month<1 || c.month>12 || c.day<1 || c.day>monthDays(c.year,c.month))
            engineError(L,"Error interpreting year, month, day, hour, minute, second as a precise point in time. Fields out of range.");
        // Studio interprets a signed duration as a whole. Its 32-bit
        // clock fields keep INT_MIN on negation. Do not overflow signed int.
        auto magnitude=[](int x)->Stamp{return x==INT_MIN?Stamp(INT_MIN):std::abs(x);};
        const bool negative=h<0 || m<0 || seconds<0 || micros<0;
        Stamp dt=(magnitude(h)*3600+magnitude(m)*60+magnitude(seconds))*1000000+std::abs(micros);
        Stamp total=utcStamp(c)*1000+(negative?-dt:dt);
        v.ms=total/1000;
        if(fn=="fromLocalTime" && inRange(v.ms)){
            c=splitDate(L,v.ms,false);
            std::tm tm{};
            tm.tm_year=c.year-1900;tm.tm_mon=c.month-1;tm.tm_mday=c.day;
            tm.tm_hour=c.h;tm.tm_min=c.m;tm.tm_sec=c.s;tm.tm_isdst=-1;
            auto t=std::mktime(&tm);
            if(t==std::time_t(-1))luaL_error(L,"local date outside platform range");
            v.ms=Stamp(t)*1000+c.ms;
        }
    }
    if(!inRange(v.ms))engineError(L,v.ms<0?
        "Below the min DateTime supported: 1400-01-01T00:00:00Z":
        "Over the max DateTime supported: 9999-12-31T23:59:59Z");
    string expr=fn=="now"?"DateTime.fromUnixTimestampMillis("+std::to_string(v.ms)+")":
        "DateTime."+fn+"("+arguments(L,1)+")";
    return pushEngine(L,v,expr);
}
int dateIndex(lua_State* L,const Engine& v,const string& key){
    if(key=="UnixTimestampMillis")lua_pushnumber(L,double(v.ms));
    else if(key=="UnixTimestamp")lua_pushnumber(L,double(v.ms/1000));
    else engineError(L,"%s is not a valid member of DateTime",key.c_str());
    return 1;
}
string padded(int x,int n=2){
    string s=std::to_string(x);if(s.size()<size_t(n))s.insert(0,n-s.size(),'0');return s;
}
string formatCalendar(lua_State* L,const Calendar& c,string_view fmt,string_view locale){
    if(fmt.size()>4096)luaL_error(L,"date format too long");
    string lang(locale.substr(0,5));
    for(char& ch:lang){
        if(ch>='A' && ch<='Z')ch=char(ch-'A'+'a');
        if(ch=='_')ch='-';
    }
    const bool ko=lang.substr(0,2)=="ko",zh=lang.substr(0,2)=="zh";
    static const char* months[]={"January","February","March","April","May","June","July","August","September","October","November","December"};
    static const char* weekdays[]={"Sunday","Monday","Tuesday","Wednesday","Thursday","Friday","Saturday"};
    static const char* korean[]={"일","월","화","수","목","금","토"};
    int day=int((utcStamp({c.year,c.month,c.day})/dayMs+700004)%7);
    string month=ko?std::to_string(c.month)+"월":months[c.month-1],week=ko?string(korean[day])+"요일":weekdays[day];
    int h12=(c.h+11)%12+1;
    string suffix=ko?(c.h<12?"오전":"오후"):(c.h<12?"AM":"PM");
    string shortWeek=ko?korean[day]:week.substr(0,3),shortMonth=ko?month:month.substr(0,3);
    if(zh){
        static const char* names[]={"日","一","二","三","四","五","六"};
        shortWeek=week=string("星期")+names[day];month=shortMonth=std::to_string(c.month)+"月";
        suffix=c.h<12?"上午":"下午";
    }
    auto y=padded(c.year,4),m=std::to_string(c.month),d=std::to_string(c.day);
    int doy=int((utcStamp({c.year,c.month,c.day})/dayMs)-yearStart(c.year)+1);
    string hm=std::to_string(h12)+":"+padded(c.m);
    string clock=zh?padded(c.h)+":"+padded(c.m):ko?suffix+" "+hm:hm+" "+suffix;
    string full=zh?y+"年"+m+"月"+d+"日":ko?y+"년 "+month+" "+d+"일":month+" "+d+", "+y;
    string brief=ko||zh?full:shortMonth+" "+d+", "+y;
    string longTime=zh?full+suffix+std::to_string(h12)+"点"+padded(c.m)+"分":full+" "+clock;
    string shortTime=brief+" "+clock;
    std::vector<std::pair<string,string>> tokens={
        {"LLLL",zh?full+week+suffix+std::to_string(h12)+"点"+padded(c.m)+"分":ko?full+" "+week+" "+clock:week+", "+longTime},
        {"llll",zh?brief+week+" "+clock:ko?brief+" "+shortWeek+" "+clock:shortWeek+", "+shortTime},
        {"LLL",longTime},{"lll",shortTime},{"LL",full},{"ll",brief},
        {"l",ko?y+". "+m+". "+d+".":zh?y+"/"+m+"/"+d:m+"/"+d+"/"+y},
        {"DDDD",padded(doy,3)},{"DDD",std::to_string(doy)},
        {"YYYY",padded(c.year,4)},{"YY",padded(c.year%100)},{"MMMM",month},{"MMM",shortMonth},
        {"MM",padded(c.month)},{"M",std::to_string(c.month)},{"DD",padded(c.day)},{"D",std::to_string(c.day)},
        {"dddd",week},{"ddd",shortWeek},{"dd",ko||zh?shortWeek:week.substr(0,2)},{"d",std::to_string(day)},
        {"HH",padded(c.h)},{"H",std::to_string(c.h)},{"hh",padded(h12)},{"h",std::to_string(h12)},
        {"mm",padded(c.m)},{"m",std::to_string(c.m)},{"ss",padded(c.s)},{"s",std::to_string(c.s)},
        {"SSS",padded(c.ms,3)},{"SS",padded(c.ms/10)},{"S",std::to_string(c.ms/100)},{"A",suffix},{"a",ko||zh?suffix:c.h<12?"am":"pm"},
        {"LTS",zh?clock+":"+padded(c.s):ko?suffix+" "+std::to_string(h12)+":"+padded(c.m)+":"+padded(c.s):std::to_string(h12)+":"+padded(c.m)+":"+padded(c.s)+" "+suffix},
        {"LT",clock},
        {"L",zh?y+"/"+padded(c.month)+"/"+padded(c.day):ko?padded(c.year,4)+". "+padded(c.month)+". "+padded(c.day)+".":padded(c.month)+"/"+padded(c.day)+"/"+padded(c.year,4)}};
    bool ja=lang.substr(0,2)=="ja",fr=lang.substr(0,2)=="fr",de=lang.substr(0,2)=="de",gb=lang=="en-gb";
    if(ja || fr || de || gb){
        static const char* frMonths[]={"janvier","février","mars","avril","mai","juin","juillet","août","septembre","octobre","novembre","décembre"};
        static const char* deMonths[]={"Januar","Februar","März","April","Mai","Juni","Juli","August","September","Oktober","November","Dezember"};
        static const char* frDays[]={"dimanche","lundi","mardi","mercredi","jeudi","vendredi","samedi"};
        static const char* deDays[]={"Sonntag","Montag","Dienstag","Mittwoch","Donnerstag","Freitag","Samstag"};
        static const char* jpDays[]={"日","月","火","水","木","金","土"};
        if(ja){month=m+"月";week=string(jpDays[day])+"曜日";shortMonth=month;shortWeek=jpDays[day];}
        else if(fr || de){
            month=fr?frMonths[c.month-1]:deMonths[c.month-1];
            week=fr?frDays[day]:deDays[day];
            shortWeek=week.substr(0,fr?3:2)+".";
            static const char* frShort[]={"janv.","févr.","mars","avr.","mai","juin","juil.","août","sept.","oct.","nov.","déc."};
            static const char* deShort[]={"Jan.","Feb.","März","Apr.","Mai","Juni","Juli","Aug.","Sept.","Okt.","Nov.","Dez."};
            shortMonth=fr?frShort[c.month-1]:deShort[c.month-1];
        }
        clock=(ja?std::to_string(c.h):padded(c.h))+":"+padded(c.m);
        string sep=de?".":"/";
        full=ja?y+"年"+month+d+"日":d+(de?". ":" ")+month+" "+y;
        brief=ja?full:d+(de?". ":" ")+shortMonth+" "+y;
        for(auto& item:tokens){
            auto& k=item.first;
            auto& v=item.second;
            if(k=="MMMM")v=month;
            if(k=="MMM")v=shortMonth;
            if(k=="dddd")v=week;
            if(k=="ddd")v=shortWeek;
            if(k=="dd")v=ja?shortWeek:week.substr(0,2);
            if(k=="LT")v=clock;
            if(k=="LTS")v=clock+":"+padded(c.s);
            if(k=="L")v=ja?y+"/"+padded(c.month)+"/"+padded(c.day):padded(c.day)+sep+padded(c.month)+sep+y;
            if(k=="l")v=ja?y+"/"+m+"/"+d:d+sep+m+sep+y;
            if(k=="LL")v=full;
            if(k=="ll")v=brief;
            if(k=="LLL")v=full+" "+clock;
            if(k=="lll")v=brief+" "+clock;
            if(k=="LLLL")v=(ja?full+week:week+(de?", ":" ")+full)+" "+clock;
            if(k=="llll")v=(ja?brief+"("+shortWeek+")":shortWeek+(de?", ":" ")+brief)+" "+clock;
            if(ja && (k=="A" || k=="a"))v=c.h<12?"午前":"午後";
        }
    }
    string out;
    while(!fmt.empty()){
        if(fmt.front()=='['){
            auto n=fmt.find(']');
            if(n==string_view::npos){out+=fmt.substr(1);break;}
            out+=fmt.substr(1,n-1);fmt.remove_prefix(n+1);continue;
        }
        bool matched=false;
        for(const auto& token:tokens)if(fmt.substr(0,token.first.size())==token.first){
            out+=token.second;fmt.remove_prefix(token.first.size());matched=true;break;
        }
        if(!matched){out+=fmt.front();fmt.remove_prefix(1);}
    }
    return out;
}
int dateMethod(lua_State* L,const Engine& v,const string& fn,const string& base){
    bool local=fn=="ToLocalTime" || fn=="FormatLocalTime";
    Calendar c=splitDate(L,v.ms,local);
    if(fn=="ToLocalTime" || fn=="ToUniversalTime"){
        lua_createtable(L,0,7);
        auto set=[&](const char* key,int x){lua_pushinteger(L,x);lua_setfield(L,-2,key);};
        set("Year",c.year);set("Month",c.month);set("Day",c.day);set("Hour",c.h);
        set("Minute",c.m);set("Second",c.s);set("Millisecond",c.ms);
        resultTable(L,0,base+")","calendar",session(L).valueOrigins.at(v.name));
        return 1;
    }
    string result;
    if(fn=="ToIsoDate")result=formatCalendar(L,c,"YYYY-MM-DD[T]HH:mm:ss[Z]","en-us");
    else if(fn=="FormatUniversalTime" || fn=="FormatLocalTime"){
        if(lua_type(L,2)!=LUA_TSTRING)luaL_error(L,"expected a format string");
        result=formatCalendar(L,c,bytes(L,2),lua_type(L,3)==LUA_TSTRING?bytes(L,3):string_view("en-us"));
    }else luaL_error(L,"unknown DateTime method");
    lua_pushlstring(L,result.data(),result.size());return 1;
}
