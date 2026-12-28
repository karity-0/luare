"""Decode Astro instruction streams and annotate their dispatch sites."""
from __future__ import annotations

import re

from vm_analyze import annotate_vm

M32 = 0xFFFFFFFF


def _bxor(a: int, b: int) -> int:
    return (a ^ b) & M32


# astro 명령어 8필드의 의미(검증됨): 1=다음pc, 3=kr(상수,salt0), 4=A(salt1),
# 5=ku(상수,salt1), 6=op(salt0), 7=C(salt3), 8=B(salt2).  (2번 필드 미사용)
_FIELD = {"op": (6, 0), "A": (4, 1), "B": (8, 2), "C": (7, 3)}


def _bh(x):
    return x & 0xFF


def _rol(x, n):
    x &= M32
    return ((x << n) | (x >> (32 - n))) & M32


_FV = [0x61707865, 0x3320646E, 0x79622D32, 0x6B206574]  # ChaCha20 "expand 32-byte k"


def _chacha_block(key, nonce, ctr):
    st = _FV + [key[i] | key[i + 1] << 8 | key[i + 2] << 16 | key[i + 3] << 24
                for i in range(0, 32, 4)]
    st += [ctr & M32] + [nonce[i] | nonce[i + 1] << 8 | nonce[i + 2] << 16
                         | nonce[i + 3] << 24 for i in range(0, 12, 4)]
    x = st[:]

    def qr(a, b, c, d):
        x[a] = (x[a] + x[b]) & M32; x[d] = _rol(x[d] ^ x[a], 16)
        x[c] = (x[c] + x[d]) & M32; x[b] = _rol(x[b] ^ x[c], 12)
        x[a] = (x[a] + x[b]) & M32; x[d] = _rol(x[d] ^ x[a], 8)
        x[c] = (x[c] + x[d]) & M32; x[b] = _rol(x[b] ^ x[c], 7)

    for _ in range(10):
        qr(0, 4, 8, 12); qr(1, 5, 9, 13); qr(2, 6, 10, 14); qr(3, 7, 11, 15)
        qr(0, 5, 10, 15); qr(1, 6, 11, 12); qr(2, 7, 8, 13); qr(3, 4, 9, 14)
    out = []
    for i in range(16):
        v = (x[i] + st[i]) & M32
        out += [v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF, (v >> 24) & 0xFF]
    return out


def _hB(cipher, key):
    """RC4 키스케줄로 ChaCha20 key(32)+nonce(12) 유도 후 ChaCha20 복호."""
    S = list(range(256)); j = 0
    for i in range(256):
        j = _bh(j + S[i] + key[i % len(key)]); S[i], S[j] = S[j], S[i]
    ks = []; a = bb = 0
    for _ in range(44):
        a = _bh(a + 1); bb = _bh(bb + S[a]); S[a], S[bb] = S[bb], S[a]
        ks.append(S[_bh(S[a] + S[bb])])
    ckey, nonce = ks[:32], ks[32:44]
    out = []
    for blk in range(0, len(cipher), 64):
        stream = _chacha_block(ckey, nonce, blk // 64)
        for t in range(min(64, len(cipher) - blk)):
            out.append(_bh(cipher[blk + t] ^ stream[t]))
    return out


class AstroParams:
    """한 astro 샘플에서 정적 복호에 필요한 파라미터."""

    def __init__(self, eH, da, M, A, protos, mfloxr_key, aerdok_key):
        self.eH = eH
        self.da = da
        self.M = M
        self.A = A
        self.protos = protos              # [(insns, start_pc)]
        self.mfloxr_key = mfloxr_key
        self.aerdok_key = aerdok_key
        self.consts = []                  # 1-based 상수풀(복원 실패 시 빈 리스트)
        self.const_ops = set()            # 피연산자 B 를 상수 인덱스로 쓰는 opcode
        self.ec = None                    # 메인 명령테이블(evaluator materialize)
        self.eF = None                    # eg-index 변환 테이블(evaluator)
        self.eJ = None                    # eg-index 변환 상수(evaluator)

    def kn(self, pc: int) -> int:
        inner = ((pc // 256) * self.M + self.A) & M32
        return _bxor(self.eH, _bxor(self.da[pc & 255], inner))

    @staticmethod
    def dP(field: int, kn: int, salt: int) -> int:
        b0 = (kn >> (salt * 8)) & 0xFF
        b1 = (kn >> ((salt + 2) * 8)) & 0xFF
        return ((field & 0xFFFF) ^ (b0 ^ b1)) & 0xFFFF

    # 필드 레이아웃(1-based, 스크립트마다 랜덤). 기본=astro.lua, _extract 가 덮어씀.
    Fop, Fa, Fb, Fc, Fj = 6, 4, 8, 7, 1

    def decode(self, km: list[int]) -> dict:
        """명령어 8필드 -> {op, A, B, C, kr, ku, next_pc}. 필드는 추출된 레이아웃."""
        kn = self._kn_cache
        op = self.dP(km[self.Fop - 1], kn, 0)
        A = self.dP(km[self.Fa - 1], kn, 1)
        B = self.dP(km[self.Fb - 1], kn, 2)
        C = self.dP(km[self.Fc - 1], kn, 3)
        kt = km[self.Fj - 1]
        nxt = -1 if kt == 65535 else self.dP(kt, kn, 3)
        return {"op": op, "A": A, "B": B, "C": C,
                "kr": km[2], "ku": km[4], "next": nxt}

    def decode_at(self, insns: list[list[int]], pc: int) -> dict:
        self._kn_cache = self.kn(pc)
        return self.decode(insns[pc])


# ---- 추출 ----------------------------------------------------------------

def _extract(src: str) -> AstroParams | None:
    # 1) 디스패처 키스트림 라인: kn = db(eH, db(da[bh(pc)+1], bn(at(pc/256)*M + A)))
    m = re.search(
        r"local \w+ = (\w+)\((\w+), \1\((\w+)\[\w+\(\w+\) \+ 1\],"
        r" \w+\(\w+\(\w+ / 256\) \* (-?\d+) \+ (\d+)\)\)\)", src)
    if not m:
        return None
    eH_var, da_name, M, A = m.group(2), m.group(3), int(m.group(4)), int(m.group(5))

    # 2) eH = bxor(XORC, jJ);  jJ == jI(무결성 상수, 4-term bxor)
    m2 = re.search(rf"{re.escape(eH_var)} = \w+\.bxor\((\d+), \w+\)", src)
    mji = re.search(
        r"\w+\.bxor\((\d+), (\d+)\) \+ \w+\.bxor\((\d+), (\d+)\) \* 256"
        r" \+ \w+\.bxor\((\d+), (\d+)\) \* 65536"
        r" \+ \w+\.bxor\((\d+), (\d+)\) \* 16777216", src)
    if not m2 or not mji:
        return None
    g = [int(x) for x in mji.groups()]
    jI = ((g[0] ^ g[1]) + (g[2] ^ g[3]) * 256
          + (g[4] ^ g[5]) * 65536 + (g[6] ^ g[7]) * 16777216) & M32
    eH = _bxor(int(m2.group(1)), jI)

    # 3) da 키스트림 테이블
    mda = re.search(rf"local {re.escape(da_name)} = \{{([\d,\s]+)\}}", src)
    if not mda:
        return None
    da = [int(x) for x in mda.group(1).split(",")]
    if len(da) < 256:
        return None

    db = m.group(1)
    # 4) 디스패처 prologue 를 `km = kj[1 + kl]` + kn 라인으로 못박는다(while true 변형 무관).
    mp = re.search(
        rf"local (\w+) = (\w+)\[1 \+ (\w+)\]\s*\n\s*local (\w+) = "
        rf"{re.escape(db)}\({re.escape(eH_var)}, {re.escape(db)}\("
        rf"{re.escape(da_name)}\[\w+\(\3\) \+ 1\]", src)
    if not mp:
        return None
    km, kj, kl, kn = mp.group(1), mp.group(2), mp.group(3), mp.group(4)

    # 4a) 필드 레이아웃(스크립트마다 랜덤). salt 는 고정(op=0,A=1,B=2,C=3).
    def fld(salt):
        mm = re.search(rf"= \w+\({re.escape(km)}\[(\d+)\], {re.escape(kn)}, {salt}\)", src)
        return int(mm.group(1)) if mm else None
    Fop, Fa, Fb, Fc = fld(0), fld(1), fld(2), fld(3)
    # 점프 필드: 디스패처가 `kl = decode(jvar, kn, 3)`; jvar = km[Fj] (raw)
    Fj = None
    mjmp = re.search(rf"{re.escape(kl)} = \w+\((\w+), {re.escape(kn)}, 3\)", src)
    if mjmp:
        mj2 = re.search(rf"local {re.escape(mjmp.group(1))} = {re.escape(km)}\[(\d+)\]", src)
        Fj = int(mj2.group(1)) if mj2 else None
    if None in (Fop, Fa, Fb, Fc, Fj):
        return None

    # 4b) proto 키: 선언 `local kl = jO.mfloxr`, `local kj = jO.aerdok`
    mk = re.search(rf"local {re.escape(kl)} = (\w+)\.(\w+)", src)
    if not mk:
        return None
    jO, mfloxr_key = mk.group(1), mk.group(2)
    ma = re.search(rf"local {re.escape(kj)} = {re.escape(jO)}\.(\w+)", src)
    if not ma:
        return None
    aerdok_key = ma.group(1)

    # 5) nazwj(파라미터수)/mhih(upvalue기술자) 키 이름 추출 후 fU proto 리터럴 파싱.
    #    일부 변형(astro2)은 proto 를 동적 구축 → 리터럴 없으면 protos=[] 로 진행
    #    (메인 함수 ec 는 proto 와 무관하므로 디컴파일 가능).
    mnz = re.search(r"for \w+ = 1, \w+\.(\w+) do\s*\n\s*\w+\[\w+ - 1\] = \w+\[\w+\]", src)
    mmh = re.search(r"\w+\.(\w+) and #\w+\.\w+ > 0", src)
    protos = []
    if mnz and mmh:
        protos = _extract_protos(src, aerdok_key, mfloxr_key, mnz.group(1), mmh.group(1))

    p = AstroParams(eH, da, M, A, protos, mfloxr_key, aerdok_key)
    p.Fop, p.Fa, p.Fb, p.Fc, p.Fj = Fop, Fa, Fb, Fc, Fj

    # ★partial-evaluator 로 로더 1회 실행 → ec/eF/eJ/상수 를 materialize(빌드 무관).
    #   cipher 재구현(_build_ec 복호, ap/X/Y, eC 복호, _recover_constants) 불필요.
    ev = _eval_loader(src)
    if ev is not None:
        p.ec = ev.get("ec")
        p.eF = ev.get("eF")
        p.eJ = ev.get("eJ")
        if ev.get("consts"):
            p.consts = ev["consts"]
            p.const_ops = _const_ops(src)
    if not p.consts:                       # 폴백(평가기 실패 시 regex/cipher)
        consts = _recover_constants(src)
        if consts is not None:
            p.consts = consts
            p.const_ops = _const_ops(src)
    return p


def _lua_list(t):
    """LuaTable(1-based) -> Python list. 원소가 LuaTable 이면 그 arr 로."""
    from vm_eval import LuaTable
    out = []
    for i in range(1, t.length() + 1):
        v = t.get(i)
        out.append(list(v.arr) if isinstance(v, LuaTable) else v)
    return out


def _eval_loader(src: str) -> dict | None:
    """로더를 evaluator 로 실행(메인 디스패치 직전 정지)해 핵심 데이터 캡처.

    반환 {ec, eF(dict), eJ, consts}. 이름은 regex 로 찾고 값은 실행으로 얻는다.
    실패 시 None → 호출측이 cipher-reimpl 로 폴백.
    """
    mch = re.search(r"for \w+ = 1, #\w+, 8 do\s*\n\s*(\w+)\[#\1 \+ 1\] = ", src)
    if not mch:
        return None
    ecname = mch.group(1)
    # eF[eC[g]] = eC[g+1] → eF 이름; eJ(=dJ) 는 디스패치 lookup 의 `- dJ]` 이름으로.
    mef = re.search(r"(\w+)\[(\w+)\[\w+\]\] = \2\[\w+ \+ 1\]", src)
    mej = re.search(r"\[\w+\(\w+\[\w+\], \(\w+ \* \d+ \+ \d+\) % \d+ \* \d+ % \d+\) - (\w+)\]", src)
    mg = re.search(r"(\w+)\[\w+\] = function\((\w+)\)\s*\n\s*if \2 ~= (\w+) then", src)
    miw = re.search(r"local function (\w+)\(\w+\)\s*\n\s*if rawget\(", src)
    try:
        from vm_eval import Interp, LuaTable
        it = Interp(src, halt_var=ecname)
        env = it.run()
        out = {}
        ec_t = env.get(ecname)
        if isinstance(ec_t, LuaTable):
            out["ec"] = _lua_list(ec_t)
        if mef:
            eF_t = env.get(mef.group(1))
            if isinstance(eF_t, LuaTable):
                out["eF"] = {k: v for k, v in eF_t.hash.items()
                             if isinstance(k, int)}
        if mej:
            out["eJ"] = env.get(mej.group(1))
        if mg:
            tbl = env.get(mg.group(1))
            guard = env.get(mg.group(3))
            iw = env.get(miw.group(1)) if miw else None
            if isinstance(tbl, LuaTable):
                consts = [None]
                for i in range(1, tbl.length() + 1):
                    v = it.call_value(tbl.get(i), [guard])
                    v = v[0] if v else None
                    if iw is not None:
                        v = it.call_value(iw, [v])
                        v = v[0] if v else None
                    consts.append(v if not isinstance(v, LuaTable) else f"#{i}")
                out["consts"] = consts
        return out
    except Exception:
        return None


def _eval_constants(src: str) -> list | None:
    """partial-evaluator(vm_eval)로 로더를 실행해 상수풀을 복원.

    로더 자신의 const-getter 테이블 + iw(언박스) 클로저를 그대로 호출하므로
    빌드마다 다른 cipher 상수를 재구현할 필요가 없다. astro/astro2 모두 동작.
    """
    mch = re.search(r"for \w+ = 1, #\w+, 8 do\s*\n\s*(\w+)\[#\1 \+ 1\] = ", src)
    mg = re.search(r"(\w+)\[\w+\] = function\((\w+)\)\s*\n\s*if \2 ~= (\w+) then", src)
    if not (mch and mg):
        return None
    ecname, tbl_name, guard_name = mch.group(1), mg.group(1), mg.group(3)
    miw = re.search(r"local function (\w+)\(\w+\)\s*\n\s*if rawget\(", src)
    try:
        from vm_eval import Interp, LuaTable
        it = Interp(src, halt_var=ecname)
        env = it.run()
        tbl, guard = env.get(tbl_name), env.get(guard_name)
        iw = env.get(miw.group(1)) if miw else None
        if not isinstance(tbl, LuaTable):
            return None
        consts = [None]
        for i in range(1, tbl.length() + 1):
            v = it.call_value(tbl.get(i), [guard])
            v = v[0] if v else None
            if iw is not None:
                v = it.call_value(iw, [v])
                v = v[0] if v else None
            consts.append(v if not isinstance(v, LuaTable) else f"#{i}")
        return consts
    except Exception:
        return None


def _extract_protos(src, aerdok_key, mfloxr_key, nazwj_key, mhih_key):
    """각 proto: (instructions, start_pc, params, upval_descriptors). 키는 추출된 이름."""
    protos = []
    pat = re.compile(
        rf'\["{re.escape(aerdok_key)}"\]\s*=\s*(\{{.*?\}}\}}|\{{\}})'
        rf'.*?\["{re.escape(mfloxr_key)}"\]\s*=\s*(\d+)'
        rf'.*?\["{re.escape(nazwj_key)}"\]\s*=\s*(\d+)'
        rf'.*?\["{re.escape(mhih_key)}"\]\s*=\s*(\{{.*?\}}|\{{\}})', re.S)
    for m in pat.finditer(src):
        rows = re.findall(r"\{(\d+(?:,\s*\d+)*)\}", m.group(1))
        insns = [[int(x) for x in r.split(",")] for r in rows]
        upvals = [{"from": "reg" if int(a) == 1 else "upval", "idx": int(b)}
                  for a, b in re.findall(r"\{(\d+),\s*(\d+)\}", m.group(4))]
        protos.append((insns, int(m.group(2)), int(m.group(3)), upvals))
    return protos


def _op_labels(src: str) -> dict[int, str]:
    """annotate_vm 주석에서 op->라벨 맵 추출."""
    labels = {}
    for m in re.finditer(r"-- \[op (\d+)\] (.+)", src):
        labels[int(m.group(1))] = m.group(2).strip()
    return labels


def _num_table(src: str, name: str) -> list[int] | None:
    m = re.search(rf"local {re.escape(name)} = \{{([\d,\s]+)\}}", src)
    return [int(x) for x in m.group(1).split(",")] if m else None


def _num_const(src: str, name: str) -> int | None:
    m = re.search(rf"local {re.escape(name)} = (\d+)\b", src)
    return int(m.group(1)) if m else None


def _recover_constants(src: str) -> list | None:
    """astro 상수풀 정적 복원: RC4->ChaCha20 문자열 디크립트(hX) + eK 디코드.

    실패(패턴 불일치) 시 None - 그래도 disassembly 자체는 나간다.
    """
    try:
        # 언어 상수: dY(tostring/type/byte 길이로 결정 -> 표준 Lua 에선 고정), ao
        dY = 0
        for term in (len("true"), len("number"), ord("1"),
                     len("string"), len("false"), len("nil")):
            dY = (dY * 38 + term + 206) & 0xFFFF
        ao = 3 * 70 + 7 * 241 + 4 * 226 + 5 * 163 + ord("A") * 47

        # ap: bxor(C1, bxor(bxor(an, ao), 0)); a=nil -> an=fallback 리터럴
        mc1 = re.search(r"\w+\.bxor\((\d+), \w+\.bxor\(\w+\.bxor\(\w+, \w+\),"
                        r" select", src)
        man = re.search(r'type\(\w+\) == "number" and \w+ or .+? or (\d+)\b', src)
        meq = re.search(r"\w+ = \w+\(\w+ \+ (\d+)\)\s*\n\s*return \w+\s*\n\s*end\)\(\)", src)
        if not (mc1 and man and meq):
            return None
        ap = (int(mc1.group(1)) ^ (int(man.group(1)) ^ ao)) & M32
        eQ = ((dY & 0xFFFF) * 40503 + ((dY >> 16) & 0xFFFF) * 59743
              + int(meq.group(1))) & M32

        # 문자열 cipher 데이터: ib = cs..ct..cu..cv ; cB ← cx/cy/cz/cA ⊕ cH
        mib = re.search(r"ipairs\(\{(\w+), (\w+), (\w+), (\w+)\}\)", src)
        # cH={4 nums} 바로 뒤 cI={식별자 4개}, 뒤이어 for 루프(cB 빌드)로 못박음
        mcb = re.search(r"local \w+ = \{(\d+), (\d+), (\d+), (\d+)\}\s*\n\s*"
                        r"local \w+ = \{([a-zA-Z_]\w*), ([a-zA-Z_]\w*), "
                        r"([a-zA-Z_]\w*), ([a-zA-Z_]\w*)\}\s*\n\s*for ", src)
        # hZ[i] = hU(cB[i], bh(<cwvar> * i + 77)) -> cw 변수명·77 추출
        mcw = re.search(r"\w+\(\w+\[\w+\], \w+\((\w+) \* \w+ \+ (\d+)\)\)", src)
        if not (mib and mcb and mcw):
            return None
        ib = []
        for nm in mib.groups():
            t = _num_table(src, nm)
            if t is None:
                return None
            ib += t
        cH = [int(mcb.group(i)) for i in range(1, 5)]
        cI = [_num_table(src, mcb.group(i)) for i in range(5, 9)]
        if any(t is None for t in cI):
            return None
        cwval = _num_const(src, mcw.group(1))
        if cwval is None:
            return None
        cw, c77 = cwval, int(mcw.group(2))
        cB = [byte ^ cH[j] for j, tab in enumerate(cI) for byte in tab]
        key = [_bh(cB[i] ^ _bh(cw * (i + 1) + c77)) for i in range(len(cB))]
        key += [_bh(dY), _bh(dY >> 8)]

        ih = _hB(ib, key)
        cnt = ih[0] + ih[1] * 256
        hX, ii = [], 2
        for _ in range(cnt):
            ln = ih[ii] + ih[ii + 1] * 256 + ih[ii + 2] * 65536 + ih[ii + 3] * 16777216
            ii += 4
            hX.append("".join(chr(ih[ii + k]) for k in range(ln)))
            ii += ln

        # eK 디코드: 1-based 상수풀. (현재 t=5=hX 인덱스, t=1=문자열 직접)
        def fc(fj, fe):
            ff = (eQ + fj * 1597 + 3735928559) & M32
            ff = (ff * 40503) & M32
            g = []
            for _ in range(fe):
                ff = (ff * 40503 + 2654435769) & M32
                g.append(_bh(ff >> 16))
            return g

        def decode_bytes(fj, c):
            ks = fc(fj, len(c))
            return [_bh(_bh(c[t] ^ _bh(ap + fj * 602 + (t + 1) * 201 + fj * (t + 1)))
                        - ks[t]) for t in range(len(c))]

        consts = [None]  # index 0 미사용(1-based)
        fj = 0
        for m in re.finditer(r"\{t = (\d+),[^}]*?c = \{([\d, ]+)\}\}", src):
            fj += 1
            t, c = int(m.group(1)), [int(x) for x in m.group(2).split(",")]
            if t == 5:
                fw = decode_bytes(fj, c)
                fz = fw[0] + fw[1] * 256 + fw[2] * 65536 + fw[3] * 16777216
                consts.append(hX[fz - 1] if 1 <= fz <= len(hX) else f"#{fz}")
            elif t == 1:
                fw = decode_bytes(fj, c)
                consts.append("".join(chr(x) for x in fw))
            else:
                consts.append(f"<t{t}>")
        return consts
    except Exception:
        return None


def _classify_ops(src: str, labels: dict[int, str]) -> dict[int, tuple]:
    """opcode -> (kind, extra). 핸들러 본문을 피연산자 변수명으로 정밀 분류.

    annotate_vm 라벨은 LOADK 를 MOVE 로 오분류(둘 다 jX(A,…))하므로 신뢰 못함.
    """
    # 필드 인덱스는 스크립트마다 랜덤 → salt(고정)로 피연산자 변수 식별.
    ko = _grp(src, r"local (\w+) = \w+\(\w+\[\d+\], \w+, 0\)")
    A = _grp(src, r"local (\w+) = \w+\(\w+\[\d+\], \w+, 1\)")
    B = _grp(src, r"local (\w+) = \w+\(\w+\[\d+\], \w+, 2\)")
    C = _grp(src, r"local (\w+) = \w+\(\w+\[\d+\], \w+, 3\)")
    if not ko:
        return {}
    # MOVE 핸들러 `jX(A, jV(B))` 에서 실제 레지스터 접근자 이름을 얻는다
    mv = re.search(rf"(\w+)\({A}, (\w+)\({B}\)\)", src)
    if not (A and B and C and mv):
        return {}
    jX, jV = mv.group(1), mv.group(2)
    e = {k: re.escape(v) for k, v in
         dict(A=A, B=B, C=C, jX=jX, jV=jV).items()}
    branch_ops = _branch_ops(src)

    def has(body, pat):
        return re.search(pat.format(**e), body) is not None

    # 핸들러 경계로 분할(opcode 변수로 못박음 - 내부 `if ks == 0` 등에 안 걸리게).
    guards = list(re.finditer(rf"(?:if|elseif) {re.escape(ko)} == (\d+) then\n", src))
    out = {}
    for idx, gm in enumerate(guards):
        op = int(gm.group(1))
        end = guards[idx + 1].start() if idx + 1 < len(guards) else gm.end() + 4000
        body = src[gm.end():end]
        word = labels.get(op, "?").split()[0] if labels.get(op) else "?"
        if has(body, r"{jX}\({A}, nil\)"):
            out[op] = ("LOADNIL",)
        elif has(body, r"{jX}\({A}, iw\("):
            out[op] = ("LOADK",)            # R[A] = K[B]
        elif has(body, r"{jX}\({A}, \w+\[iw\("):
            out[op] = ("GETGLOBAL",)        # R[A] = _G[K[B]]
        elif has(body, r"{jX}\({A}, {jV}\({B}\)\)"):
            out[op] = ("MOVE",)
        elif has(body, r"{jX}\({A}, dA\("):
            out[op] = ("GETUPVAL",)
        elif re.search(rf"dE?\(\w+, {e['B']}, {e['jV']}\({e['A']}\)\)", body):
            out[op] = ("SETUPVAL",)
        elif has(body, r"{jX}\({A}, not {jV}\({B}\)\)"):
            out[op] = ("UNOP", "not ")
        elif has(body, r"{jX}\({A}, \w+\({jV}\({B}\)\) \.\. \w+\({jV}\({C}\)\)\)"):
            out[op] = ("BINOP", "..")
        elif has(body, r"{jX}\({A}, \{{\}}\)"):
            out[op] = ("NEWTABLE",)
        elif has(body, r"{jX}\({A}, {jV}\({B}\)\[{jV}\({C}\)\]\)"):
            out[op] = ("GETTABLE",)
        elif has(body, r"{jX}\({A}, {jV}\({B}\)\[iw\(fJ\({C}"):
            out[op] = ("GETTABLE_K",)            # R[A] = R[B][K[C]]
        elif has(body, r"{jX}\({A}, {jV}\({B}\)\[1 \+ {C}\]\)"):
            out[op] = ("GETTABLE_I",)            # R[A] = R[B][C+1]
        elif re.search(rf"\w+\[iw\(fJ\({e['B']}, eM\)\)\] = {e['jV']}\({e['A']}\)", body):
            out[op] = ("SETGLOBAL",)             # _G[K[B]] = R[A]
        elif re.search(rf"jR\[ci\[1 \+ {e['B']}\]\]\[iw\(fJ\({e['C']}.*= {e['jV']}\({e['A']}\)",
                       body):
            out[op] = ("SETTABLE_K",)            # R[B][K[C]] = R[A]
        elif re.search(rf"jR\[ci\[1 \+ {e['B']}\]\]\[1 \+ {e['C']}\] = {e['jV']}\({e['A']}\)",
                       body):
            out[op] = ("SETTABLE_I",)            # R[B][C+1] = R[A]
        elif has(body, r"{jX}\({A}, -{jV}\({B}\)\)"):
            out[op] = ("UNOP", "-")
        elif has(body, r"{jX}\({A}, #{jV}\({B}\)\)"):
            out[op] = ("UNOP", "#")
        elif has(body, r"{jX}\({A}, {jV}\({B}\) and {jV}\({C}\)\)"):
            out[op] = ("BINOP", "and")
        elif has(body, r"{jX}\({A}, {jV}\({B}\) or {jV}\({C}\)\)"):
            out[op] = ("BINOP", "or")
        elif has(body, r"{jX}\({A}, {jV}\({B}\) and iw\(fJ\({C}"):
            out[op] = ("BINOP_KC", "and")
        elif has(body, r"{jX}\({A}, {jV}\({B}\) or iw\(fJ\({C}"):
            out[op] = ("BINOP_KC", "or")
        elif has(body, r"{jX}\({A}, \w+\({jV}\({B}\), {jV}\({C}\)\)\)"):
            out[op] = ("BINOP", _OPSTR.get(word, "?"))
        elif has(body, r"{jX}\({A}, \w+\({jV}\({B}\), iw\(fJ\({C}"):
            out[op] = ("BINOP_KC", _OPSTR.get(word, "?"))
        elif has(body, r"{jX}\({A}, \w+\(iw\(fJ\({B}, eM\)\), {jV}\({C}\)\)\)"):
            out[op] = ("BINOP_KB", _OPSTR.get(word, "?"))
        elif re.search(rf"\w+\[{e['A']} \+ 1\]\[\d+\] =", body):
            out[op] = ("NOP",)                   # 자기-proto opcode 자가패치(프로그램 무효과)
        elif has(body, r"{jX}\({A}, \w+\({B}, 1\)\)"):
            out[op] = ("LOADBOOL",)              # R[A] = (B == 1)
        elif re.search(rf"jR\[ci\[1 \+ {e['A']}\]\] = iw\(fJ\({e['B']}, eM\)\)\s*\n\s*"
                       rf"\w+\[iw\(fJ\({e['C']}, eM\)\)\] = jR", body):
            out[op] = ("LOADK_SETGLOBAL",)       # R[A]=K[B]; _G[K[C]]=R[A]
        elif "jU = {fr =" in body:
            out[op] = ("CALLPREP",)              # 호출 프레임 준비: fn=R[A]
        elif "if jU and jU.fn then" in body:
            out[op] = ("CALLEXEC",)              # 준비된 호출 실행
        elif re.search(r"if jU then\s*\n\s*if \w+ == 0 then", body):
            out[op] = ("CALLRET",)               # 호출 결과 수집
        elif re.search(rf"jR\[ci\[1 \+ {e['A']}\]\] = iw\(fJ\({e['B']}, eM\)\)\s*\n\s*"
                       rf"local \w+ = ci\[1 \+ {e['C']}\]", body):
            out[op] = ("LOADK_CALL",)            # R[A]=K[B]; CALL R[C](R[C+1..])
        elif op in branch_ops:
            out[op] = _branch_kind(body, e)
        elif has(body, r"fU\[{B} \+ 1\]"):
            out[op] = ("CLOSURE",)
        elif re.search(rf"{e['jX']}\({e['A']}, {e['B']}\)", body):
            out[op] = ("LOADIMM",)
        elif "= jP[" in body:
            out[op] = ("VARARG",)
        elif re.search(rf"jR\[ci\[1 \+ {e['A']}\]\]\[{e['jV']}\({e['B']}\)\] ="
                       rf" {e['jV']}\({e['C']}\)", body):
            out[op] = ("SETTABLE",)
        elif "ek(" in body and re.search(r"jR\[\w+\]", body) and "for" in body \
                and "jP[" not in body and word in ("CALL", "?"):
            out[op] = ("CALL",)
        elif re.search(r"\n\s*return\b", body):
            out[op] = ("RETURN",)
        else:
            out[op] = ("?",)
    return out


def _grp(src, pat):
    m = re.search(pat, src)
    return m.group(1) if m else None


def _classify_eg(src: str, params) -> dict[int, tuple]:
    """메인 function-table 디스패치(eg/bS) 핸들러 분류 → {raw_op: kind}.

    메인은 nested if-chain 과 **opcode 번호·로컬 이름이 다른** 함수테이블 디스패치라
    (`bS[transform(op)] = function(A,B,C,...)`) 별도 분류한다. 핸들러 이름(set/get
    접근자, 상수 getter/unwrap, 글로벌테이블)을 eg MOVE/GETGLOBAL 핸들러에서 추출.
    op→idx 변환은 evaluator 의 eF/eJ + 변환상수 로 계산. astro 처럼 ISA 가
    nested 와 일치하면 같은 결과(무해), astro2 처럼 다르면 교정.
    """
    if params.eF is None:
        return {}
    # 디스패치 lookup: <bS>[<ci>(<eF>[op], (op*c1+c2)%c3*c4%c5) - <eJ>]
    ml = re.search(r"(\w+)\[\w+\(\w+\[\w+\], \(\w+ \* (\d+) \+ (\d+)\) % (\d+)"
                   r" \* (\d+) % (\d+)\) - (\w+)\]", src)
    if not ml:
        return {}
    bS = ml.group(1)
    c1, c2, c3, c4, c5 = (int(ml.group(i)) for i in range(2, 7))
    eF, eJ = params.eF, params.eJ
    if eJ is None:
        return {}

    # eg 핸들러 정의: bS[idx] = function(p0, p1, p2, ...)
    hdefs = {}
    for m in re.finditer(rf"{re.escape(bS)}\[(\d+)\] = function\(([^)]*)\)", src):
        ps = [x.strip() for x in m.group(2).split(",") if x.strip()]
        # function(...) + 내부 `local A, B, C, ... = ...` 언팩이면 그 변수들을 operand 로
        if ps == ["..."]:
            mu = re.search(r"^\s*local ((?:\w+, ){2,}\w+) = \.\.\.",
                           src[m.end():m.end() + 160], re.M)
            if mu:
                ps = [x.strip() for x in mu.group(1).split(",")]
        if len(ps) >= 3:
            hdefs[int(m.group(1))] = (m.end(), ps)
    if not hdefs:
        return {}
    # 접근자/상수 이름 추출: MOVE `jX(p0, jV(p1))`, GETGLOBAL `jX(p0, bD[iw(fJ(p1`
    mv = re.search(rf"{re.escape(bS)}\[\d+\] = function\((\w+), (\w+),[^)]*\)\s*\n\s*"
                   rf"(\w+)\(\1, (\w+)\(\2\)\)", src)
    # GETGLOBAL eg 핸들러에서 글로벌테이블/unwrap/getconst 이름 추출(eg 스코프로 못박음)
    gg = re.search(rf"{re.escape(bS)}\[\d+\] = function\((\w+), (\w+),[^)]*\)\s*\n\s*"
                   rf"\w+\(\1, (\w+)\[(\w+)\((\w+)\(\2,", src)
    if not mv:
        return {}
    jX, jV = mv.group(3), mv.group(4)
    bD = gg.group(3) if gg else None
    iwn = gg.group(4) if gg else None
    fJn = gg.group(5) if gg else None

    def body_of(idx):
        start, _ = hdefs[idx]
        return src[start:start + 400]

    def classify(idx, ps):
        if len(ps) < 3:
            return ("?",)
        A, B, C = ps[0], ps[1], ps[2]
        b = body_of(idx)
        if re.search(rf"{jX}\({A}, {jV}\({B}\)\)", b):
            return ("MOVE",)
        if re.search(rf"{jX}\({A}, nil\)", b):
            return ("LOADNIL",)
        if iwn and re.search(rf"{jX}\({A}, {re.escape(bD)}\[{iwn}\({fJn}\({B}", b):
            return ("GETGLOBAL",)
        if iwn and re.search(rf"{jX}\({A}, {iwn}\({fJn}\({B}", b):
            return ("LOADK",)
        if iwn and re.search(rf"\] = {iwn}\({fJn}\({B}", b) \
                and ("if not" in b or "for " in b):
            # nargs/nres 가 어느 param(=어느 필드)에서 오는지 핸들러에서 추출.
            # params=(A,B,C,ku,kr,kn): p3=ku=field5(km[4]), p4=kr=field3(km[2])
            mn = re.search(r"= \w+\((\w+), \w+, 0\)", b)
            mr = re.search(r"= \w+\((\w+), \w+, 1\)", b)

            def fld(pm):
                if pm and pm in ps:
                    return {3: 4, 4: 2}.get(ps.index(pm), 2)
                return None
            return ("LOADK_CALL", fld(mn.group(1)) if mn else None,
                    fld(mr.group(1)) if mr else None)
        if re.search(rf"\n\s*return\b", b):
            return ("RETURN",)
        if "= jP[" in b or re.search(r"= \w+\[\w+ \+ \w+\]", b):
            return ("VARARG",)
        if re.search(r"\w+\(\w+\(\w+, \d+, \w+\)\)", b) or "for " in b:
            return ("CALL",)
        return ("?",)

    kind_by_idx = {idx: classify(idx, ps) for idx, (start, ps) in hdefs.items()}

    def op_to_idx(op):
        return ((eF.get(op, 0) ^ ((op * c1 + c2) % c3 * c4 % c5)) & M32) - eJ

    out = {}
    for op in range(512):                  # 가능한 raw opcode 전수 → idx → kind
        idx = op_to_idx(op)
        if idx in kind_by_idx and kind_by_idx[idx][0] != "?":
            out[op] = kind_by_idx[idx]
    return out


def _branch_kind(body, e):
    """분기(kw=true) 핸들러 → 조건 분기면 ("COND", template), 루프류면 ("LOOP",)/("JMP",).

    조건은 `if <COND> then ... kl = ks - 1` 의 COND 를 추출해 {A}/{C}/{KC} 템플릿화.
    무조건 점프(LOADBOOL 류, 조건 없이 kl=kq-1)는 JMP.
    """
    A, C, B = e["A"], e["C"], e["B"]
    # 무조건 점프: 조건 없이 곧장 kw=true (예: kl = kq - 1)
    if re.match(r"\s*kw = true", body):
        return ("JMP_A",)                       # 타깃 A-1
    m = re.search(r"if (.+?) then\s*\n\s*if \w+ > 0 and \w+ <= #\w+ then", body, re.S)
    if not m:
        return ("LOOP",)                        # FORLOOP/TFORLOOP 등 복합
    cond = m.group(1)
    # 토큰을 표현식 템플릿으로 정규화
    cond = re.sub(rf"jR\[ci\[1 \+ {A}\]\]", "{A}", cond)
    cond = re.sub(rf"jR\[ci\[1 \+ {C}\]\]", "{C}", cond)
    cond = re.sub(rf"iw\(fJ\({C}, eM\)\)", "{KC}", cond)
    cond = re.sub(rf"\({C} == 1\)", "{BOOLC}", cond)
    if "jR[" in cond or "fJ(" in cond:          # 못 푼 토큰 남으면 포기
        return ("LOOP",)
    return ("COND", cond.strip())


_OPSTR = {"ADD": "+", "SUB": "-", "MUL": "*", "DIV": "/", "MOD": "%",
          "POW": "^", "CONCAT": ".."}

_CONST_KINDS = {"LOADK", "GETGLOBAL", "SETGLOBAL", "GETTABLE_K", "SETTABLE_K",
                "BINOP_KC", "BINOP_KB", "LOADK_SETGLOBAL", "LOADK_CALL"}


def _lua_lit(v) -> str:
    if isinstance(v, str):
        if v.startswith("#"):                 # 미해석 hX 인덱스
            return f"K{v}"
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return str(v)


def _branch_ops(src: str) -> set[int]:
    """조건/루프 점프 opcode(핸들러에 `kw = true`)."""
    ko = _grp(src, r"local (\w+) = \w+\(\w+\[\d+\], \w+, 0\)")
    if not ko:
        return set()
    guards = list(re.finditer(rf"(?:if|elseif) {re.escape(ko)} == (\d+) then\n", src))
    out = set()
    for i, g in enumerate(guards):
        end = guards[i + 1].start() if i + 1 < len(guards) else g.end() + 4000
        if "kw = true" in src[g.end():end]:
            out.add(int(g.group(1)))
    return out


def _astro_ap(src: str) -> int | None:
    """ap 시드(canonical: a=nil → an=fallback, vararg 0). 모든 상수 추출(하드코딩 X)."""
    # ao = #"nil"*K1 + #"boolean"*K2 + #"true"*K3 + #"false"*K4 + byte("A")*K5  (전부 랜덤)
    mao = re.search(r'#"nil" \* (\d+) \+ #"boolean" \* (\d+) \+ #"true" \* (\d+)'
                    r' \+ #"false" \* (\d+) \+ string\.byte\("A"\) \* (\d+)', src)
    mc1 = re.search(r"\w+\.bxor\((\d+), \w+\.bxor\(\w+\.bxor\(\w+, \w+\), select", src)
    man = re.search(r'type\(\w+\) == "number" and \w+ or .+? or (\d+)\b', src)
    if not (mao and mc1 and man):
        return None
    k = [int(x) for x in mao.groups()]
    ao = 3 * k[0] + 7 * k[1] + 4 * k[2] + 5 * k[3] + ord("A") * k[4]
    return (int(mc1.group(1)) ^ (int(man.group(1)) ^ ao)) & M32


def _astro_xy(src: str):
    """복호 키스트림의 두 매직상수 X,Y: `(ap + (i-1)*X*40503 + Y + (i-1)^2)` (랜덤)."""
    m = re.search(r"\(ap \+ \(\w+ - 1\) \* (\d+) \* 40503 \+ (\d+) \+", src)
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


def _build_ec(src: str):
    """메인 바이트코드: 소스블롭(dZ)을 ap-키스트림 복호 후 8필드 청크 + 정적 패치.
    반환 (ec, ecname). ecname=메인 명령테이블 변수명(스크립트마다 ec/dr/... 다름)."""
    ap = _astro_ap(src)
    X, Y = _astro_xy(src)
    # 청크 루프: `for i=1,#<src>,8 do <ec>[#<ec>+1] = {...}` → src·ec 이름
    mch = re.search(r"for \w+ = 1, #(\w+), 8 do\s*\n\s*(\w+)\[#\2 \+ 1\] = ", src)
    if ap is None or X is None or not mch:
        return None, None
    dZ = _num_table(src, mch.group(1))
    ecname = mch.group(2)
    if dZ is None:
        return None, None
    dZ = dZ[:]
    for ea in range(1, len(dZ) + 1):
        dZ[ea - 1] ^= (ap + (ea - 1) * X * 40503 + Y + (ea - 1) * (ea - 1)) & M32
    ec = [dZ[i:i + 8] for i in range(0, len(dZ), 8)]
    # 정적 패치: <ec>[idx][field] = val (소스가 필드 인덱스 명시 — 자기서술적)
    for m in re.finditer(rf"{re.escape(ecname)}\[(\d+)\]\[(\d+)\] = (\d+)", src):
        idx, fld, val = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= idx <= len(ec) and 1 <= fld <= 8:
            ec[idx - 1][fld - 1] = val
    return ec, ecname


def _const_ops(src: str) -> set[int]:
    """피연산자 B(ks)를 상수 인덱스로 쓰는 opcode 집합.

    디스패처에서 `local ks = dP(km[8], kn, 2)` 의 B 변수명을 찾고,
    각 `ko == N` 핸들러 본문이 `fJ(<Bvar>` 를 호출하면 그 op 는 상수 사용.
    """
    mb = re.search(r"local (\w+) = \w+\(\w+\[8\], \w+, 2\)", src)
    if not mb:
        return set()
    bvar = mb.group(1)
    ops = set()
    # 각 핸들러 블록을 ko == N 으로 잘라 본문에서 fJ(bvar 검사
    parts = re.split(r"if (?:ko|\w+) == (\d+) then", src)
    for i in range(1, len(parts), 2):
        op, body = int(parts[i]), parts[i + 1]
        if re.search(rf"\w*[fF]J?\(\s*{re.escape(bvar)}\b", body):
            ops.add(op)
    return ops


# ---- 방출 ----------------------------------------------------------------

def lift(src: str) -> str | None:
    """deobfuscated astro 소스 -> Lua 의사코드. 프론트엔드(IR) + 백엔드 조합."""
    ir = to_ir(src)
    if ir is None:
        return None
    from vm_decompile import decompile
    return decompile(ir)


# ---- IR 프론트엔드 (astro 전용; 백엔드는 target-agnostic) -----------------

def _func_ir(params, name, fid, insns, start, nparams, upvals, ops, branch):
    """한 함수를 정규화 IR 명령어 리스트로. succ 는 분기면 [taken, fall]."""
    nodes = []
    for pc, km in enumerate(insns):
        params._kn_cache = params.kn(pc)
        d = params.decode(km)
        op, a, b, c = d["op"], d["A"], d["B"], d["C"]
        kd = ops.get(op, ("?",))
        k = kd[0]
        n = {"pc": pc, "op": op, "kind": k, "a": a, "b": b, "c": c}
        if k in ("BINOP", "BINOP_KC", "BINOP_KB", "UNOP"):
            n["opstr"] = kd[1] if len(kd) > 1 else "?"
        # 상수 피연산자 인덱스: kind 에 따라 B 또는 C
        kc = {"GETTABLE_K": c, "SETTABLE_K": c, "BINOP_KC": c}.get(k, b)
        if (k in _CONST_KINDS or op in params.const_ops) \
                and 1 <= kc < len(params.consts):
            n["const"] = params.consts[kc]
        if k == "COND":                      # 조건 분기: 템플릿 + {KC} 상수
            n["cond"] = kd[1]
            if 1 <= c < len(params.consts):
                n["constC"] = params.consts[c]
        if k == "LOADK_SETGLOBAL" and 1 <= c < len(params.consts):
            n["constC"] = params.consts[c]   # 두 번째 상수(C)
        if k == "LOADK_CALL":                # 융합 LOADK+CALL: 인자수/반환수 디코드
            naf = kd[1] if len(kd) > 1 and kd[1] is not None else 2   # 기본 kr=field3
            nrf = kd[2] if len(kd) > 2 and kd[2] is not None else 4   # 기본 ku=field5
            n["nargs"] = params.dP(km[naf], params._kn_cache, 0) - 1
            n["nres"] = params.dP(km[nrf], params._kn_cache, 1) - 1
        if op >= 256:
            n["kind"] = "PATCHED"
            n["succ"] = []
        elif k == "JMP_A":                   # 무조건 점프 → A-1
            n["succ"] = [a - 1] if a - 1 >= 0 else [-1]
        else:
            fall = d["next"]                 # decode 가 Fj 필드로 계산한 threaded next
            if op in branch:
                n["branch"] = True
                n["succ"] = ([b - 1] if b - 1 >= 0 else []) + [fall]
            else:
                n["succ"] = [fall]
        nodes.append(n)
    return {"id": fid, "name": name, "params": nparams, "start": start,
            "upvals": upvals, "instructions": nodes}


def _ee_set(src: str) -> set[int]:
    """제어(implicit jump) opcode 집합 `ee` — 핸들러 없이 다음 pc 만 정함."""
    ee = set()
    for m in re.finditer(r"\bee\[(\d+)\] = true", src):
        ee.add(int(m.group(1)))
    for m in re.finditer(r"\bee\[\w+\(\w+\((\d+),", src):   # ee[db(db(N,k),k)] = N
        ee.add(int(m.group(1)))
    return ee


def _jit_resolve(src: str, params, ec: list, start: int, ecname: str) -> list:
    """★정적 심볼릭 엔진: VM 의 self-modifying(JIT opcode) 패칭을 정적 재현.

    패처 op(eg-index 240)는 자기 A/B 만으로 `ec[A][6] = dP(B, kn(A), 0)` 패치
    (런타임 페이로드 값 무의존). 도달가능 walk 중 패처를 만나면 적용, 패치로
    새로 풀린 명령어가 또 도달가능해지므로 fixpoint 까지 반복 → 92/92 복원.
    """
    # eg-index 변환식 + 패처 eg-index (구조). eF/eJ 값은 evaluator 우선.
    mtr = re.search(r"\(\w+ \* (\d+) \+ (\d+)\) % (\d+) \* (\d+) % (\d+)\) - ", src)  # 변환 상수
    mpz = re.search(rf"\beg\[(\d+)\] = function[^\n]*\n(?:[^\n]*\n){{0,4}}?[^\n]*"
                    rf"{re.escape(ecname)}\[\w+ \+ 1\]\[\d+\] =", src)        # 패처 eg-index
    if not (mtr and mpz):
        return ec
    if params.eF is not None and params.eJ is not None:
        eF, eJ = params.eF, params.eJ                # evaluator materialize
    else:                                            # cipher-reimpl 폴백
        ap = _astro_ap(src)
        mef = re.search(r"for \w+ = 1, #(\w+), 2 do\s*\n\s*\w+\[\1\[\w+\]\] = \1\[\w+ \+ 1\]", src)
        mjt = re.search(r"= \w+\(\w+\(\w+\(0\), (\d+)\), (\d+)\)", src)
        if ap is None or not (mef and mjt):
            return ec
        eC = _num_table(src, mef.group(1))
        if eC is None:
            return ec
        X, Y = _astro_xy(src)
        eC = eC[:]
        for d in range(1, len(eC) + 1):
            eC[d - 1] ^= (ap + (d - 1) * X * 40503 + Y + (d - 1) * (d - 1)) & M32
        eF = {eC[g]: eC[g + 1] for g in range(0, len(eC) - 1, 2)}
        eJ = ((params.kn(0) ^ params.eH) ^ int(mjt.group(1)) ^ int(mjt.group(2))) & M32
    c1, c2, c3, c4, c5 = (int(mtr.group(i)) for i in range(1, 6))
    patcher_idx = int(mpz.group(1))

    def egidx(cd):
        return ((eF.get(cd, 0) ^ ((cd * c1 + c2) % c3 * c4 % c5)) & M32) - eJ

    def dec(pc):
        params._kn_cache = params.kn(pc)
        return params.decode(ec[pc])

    fop, fj = params.Fop - 1, params.Fj - 1
    for _ in range(40):
        reach, stack, newp = set(), [start], False
        while stack:
            pc = stack.pop()
            if pc in reach or not (0 <= pc < len(ec)):
                continue
            reach.add(pc)
            d = dec(pc)
            op = d["op"]
            if op >= 256:
                continue
            if egidx(op) == patcher_idx:                  # 패처 → 정적 패치 적용
                A, B = d["A"], d["B"]
                yt = params.dP(B, params.kn(A), 0)
                if 0 <= A < len(ec) and ec[A][fop] != yt:
                    ec[A][fop] = yt
                    newp = True
            kt = ec[pc][fj]
            fall = -1 if kt == 65535 else params.dP(kt, params._kn_cache, 3)
            for s in ([d["B"] - 1, fall] if op in _BR_CACHE and d["B"] - 1 >= 0 else [fall]):
                if s >= 0:
                    stack.append(s)
        if not newp:
            break
    return ec


_BR_CACHE: set[int] = set()   # _jit_resolve 가 쓸 분기 op (to_ir 에서 채움)


def to_ir(src: str) -> dict | None:
    """deobfuscated astro 소스 -> 정규화 IR(JSON-able). 프론트엔드 경계.

    새 obfuscator 지원 = 같은 IR 스키마를 뱉는 프론트엔드만 작성하면
    백엔드(vm_decompile)는 그대로 재사용된다.
    """
    params = _extract(src)
    if params is None:
        return None
    labels = _op_labels(annotate_vm(src))
    ops = _classify_ops(src, labels)
    if not ops:
        return None
    branch = _branch_ops(src)
    ee = _ee_set(src)
    for op in ee:                       # 제어 op 은 JMP kind 로
        ops.setdefault(op, ("JMP",))
    funcs = []
    for fi, (insns, start, nparams, upvals) in enumerate(params.protos):
        funcs.append(_func_ir(params, f"F{fi}", f"F{fi}", insns, start,
                              nparams, upvals, ops, branch))
    # 메인 명령테이블: evaluator materialize 우선, 실패 시 _build_ec(복호) 폴백
    mch = re.search(r"for \w+ = 1, #\w+, 8 do\s*\n\s*(\w+)\[#\1 \+ 1\] = ", src)
    ecname = mch.group(1) if mch else None
    ec = params.ec if params.ec is not None else (_build_ec(src)[0] if ecname else None)
    if ec and ecname:
        # 메인 시작 pc: main 디스패처가 <ec>[1+pcvar] 인덱스, 그 pcvar 의 초기값
        mstart = 0
        mpv = re.search(rf"\b{re.escape(ecname)}\[1 \+ (\w+)\]", src)
        if mpv:
            mi = re.search(rf"local {re.escape(mpv.group(1))} = (\d+)\b", src)
            mstart = int(mi.group(1)) if mi else 0
        _BR_CACHE.clear(); _BR_CACHE.update(branch)
        ec = _jit_resolve(src, params, ec, mstart, ecname)   # ★ JIT 패칭 정적 해소
        # 메인은 function-table 디스패치 → eg 분류로 **? 인 op 만 보강**(definite 는
        # 유지). astro 처럼 if-chain ISA 가 메인과 일치하면 ? 가 없어 eg 무영향;
        # astro2 처럼 다르면 nested 가 ? 낸 메인 op 들을 eg 가 채운다.
        try:
            eg = _classify_eg(src, params)
        except Exception:
            eg = {}
        main_ops = dict(ops)
        for op, k in eg.items():
            if ops.get(op, ("?",))[0] == "?":
                main_ops[op] = k
        funcs.append(_func_ir(params, "main", "main", ec, mstart, 0, [], main_ops, branch))
    return {"target": "astro", "constants": params.consts, "functions": funcs}
