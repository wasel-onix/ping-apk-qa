#!/usr/bin/env python3
"""Catch wide-register overflow in a built APK - the VerifyError family that
rejects a whole class at first use, after the app has already launched.

    python3 widecheck_apk.py app.apk [--dexdump /path/to/dexdump]

Workflow step for .github/workflows/emulator-qa.yml, right after the
"Download APK and verify sha256" step (the runner already has dexdump):

    - name: Wide-register overflow gate (VerifyError family)
      run: |
        set -euo pipefail
        DD=$(ls "$ANDROID_HOME"/build-tools/*/dexdump | sort -V | tail -1)
        python3 qa/widecheck_apk.py ping.apk --dexdump "$DD"

Exit code 1 fails the job, so a build that would die with
"VerifyError: wide register index out of range" never reaches a device.

A wide (long/double) instruction that writes register v needs v+1 to exist in
the method's register file. smali assembles it happily; the ART verifier does
not, and the app dies with `VerifyError: ... wide register index out of range`
the first time the class is touched.
"""
import re, subprocess, sys, tempfile, zipfile, os, glob, shutil

WIDE_DST = ("const-wide", "move-wide", "move-result-wide", "neg-long", "not-long",
            "int-to-long", "int-to-double", "long-to-double", "float-to-double",
            "double-to-long", "add-long", "sub-long", "mul-long", "div-long",
            "rem-long", "and-long", "or-long", "xor-long", "shl-long", "shr-long",
            "ushr-long", "add-double", "sub-double", "mul-double", "div-double",
            "rem-double")

REF_W = ("move-result-object", "move-object", "move-object/from16", "move-object/16",
         "new-instance", "const-string", "const-string/jumbo", "sget-object",
         "iget-object", "check-cast", "new-array", "move-exception", "const-class",
         "aget-object")
WIDE_W = ("const-wide", "move-wide", "move-result-wide", "int-to-long", "int-to-double",
          "long-to-double", "float-to-double", "add-long", "sub-long", "mul-long",
          "div-long", "rem-long", "and-long", "or-long", "xor-long", "neg-long", "not-long")
NARROW_W = ("move-result", "move", "move/from16", "move/16", "const/4", "const/16",
            "const", "const/high16", "sget", "iget", "iget-boolean",
            "add-int", "sub-int", "mul-int", "div-int", "rem-int", "and-int", "or-int",
            "xor-int", "shl-int", "shr-int", "ushr-int", "add-int/lit8", "sub-int/lit8",
            "mul-int/lit8", "div-int/lit8", "rem-int/lit8", "and-int/lit8", "or-int/lit8",
            "xor-int/lit8", "shl-int/lit8", "shr-int/lit8", "ushr-int/lit8",
            "array-length", "instance-of", "long-to-int", "double-to-int",
            "float-to-int", "int-to-byte", "int-to-char", "int-to-short", "aget",
            "aget-boolean", "aget-wide")

V = re.compile(r"v(\d+)")
RANGE = re.compile(r"^\s+0x([0-9a-f]+) - 0x([0-9a-f]+)$")


def kind_of(op):
    if op in REF_W or op.startswith(("move-object", "const-string", "sget-object", "iget-object")):
        return "ref"
    if op in WIDE_W or op.startswith(("const-wide", "move-wide", "add-long", "sub-long",
                                      "mul-long", "div-long", "rem-long", "and-long",
                                      "or-long", "xor-long", "shl-long", "shr-long",
                                      "ushr-long", "int-to-long", "int-to-double")):
        return "wide"
    if op in NARROW_W or op.startswith(("const/", "move-result", "add-int", "sub-int",
                                        "mul-int", "div-int", "rem-int", "and-int",
                                        "or-int", "xor-int", "shl-int", "shr-int",
                                        "ushr-int")):
        return "narrow"
    return None



METHOD = re.compile(r"^\s+name\s+: '(.*)'")
REGS = re.compile(r"^\s+registers\s+: (\d+)")
INS = re.compile(r"^\s+ins\s+: (\d+)")
INSN = re.compile(r"\|\d{4}: ([a-z0-9/\-]+)\s*(.*)$")
VREG = re.compile(r"v(\d+)")


def find_dexdump(explicit=None):
    if explicit:
        return explicit
    for c in (shutil.which("dexdump"), os.environ.get("DEXDUMP")):
        if c:
            return c
    home = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or ""
    for p in glob.glob(os.path.join(home, "build-tools", "*", "dexdump")):
        return p
    return None


def check(apk, dexdump):
    tmp = tempfile.mkdtemp()
    with zipfile.ZipFile(apk) as z:
        dexes = [n for n in z.namelist() if re.match(r"classes\d*\.dex$", n)]
        z.extractall(tmp, members=dexes)
    issues = []
    for d in sorted(dexes):
        raw = subprocess.run([dexdump, "-d", os.path.join(tmp, d)],
                             capture_output=True).stdout
        out = raw.decode("utf-8", "replace")
        cls = meth = None
        regs = None
        ins_n = 0
        for line in out.splitlines():
            if line.startswith("  Class descriptor"):
                cls = line.split("'")[1] if "'" in line else None
                continue
            m = METHOD.match(line)
            if m:
                meth = m.group(1)
                regs = None
                continue
            r = REGS.match(line)
            if r:
                regs = int(r.group(1))
                continue
            r = INS.match(line)
            if r:
                ins_n = int(r.group(1))
                continue
            if "|" not in line:
                continue
            tail = line.split("|")[-1]
            if ": " not in tail:
                continue
            ins = tail.split(": ", 1)[1]
            bits = ins.split(None, 1)
            if not bits:
                continue
            op, rest = bits[0], (bits[1] if len(bits) > 1 else "")
            locals_n = (regs - ins_n) if regs is not None else 0
            if op in ("cmp-long", "cmp-double"):
                vs = [int(x) for x in VREG.findall(rest)]
                for v in vs[1:]:
                    if v + 1 >= regs:
                        issues.append((d, cls, meth, regs, line.strip()))
                        break
                continue
            if op.startswith(WIDE_DST):
                m2 = VREG.search(rest)
                if m2 and int(m2.group(1)) + 1 >= regs:
                    issues.append((d, cls, meth, regs, line.strip()))
    return issues


def analyze(cls, meth, insns, ranges):
    out = []
    for (start, end) in ranges:
        kinds = {}
        for addr, op, rest in insns:
            if addr < start or addr >= end:
                continue
            k = kind_of(op)
            if not k:
                continue
            m = V.search(rest)
            if not m:
                continue
            kinds.setdefault(int(m.group(1)), set()).add(k)
        for reg, ks in kinds.items():
            if len(ks) > 1:
                out.append("%s->%s try[0x%04x-0x%04x] v%d has %s" %
                           (cls, meth, start, end, reg, "/".join(sorted(ks))))
    return out



def own_try_types(apk, dexdump, prefixes):
    """Try-range type-merge heuristic, restricted to classes we hand-wrote.

    Real Kotlin/Java bytecode legitimately shows thousands of these (3001 in the
    shipped 686 baseline), so this is NOT a whole-APK gate. For hand-written smali
    it is precise: every try region we write must contain a single call and no
    register that changes type, or the api36 verifier can reject the whole class.
    """
    tmp = tempfile.mkdtemp()
    with zipfile.ZipFile(apk) as z:
        dexes = [n for n in z.namelist() if re.match(r"classes\d*\.dex$", n)]
        z.extractall(tmp, members=dexes)
    issues = []
    for d in sorted(dexes):
        raw = subprocess.run([dexdump, "-d", os.path.join(tmp, d)], capture_output=True).stdout
        cls = None; meth = None; insns = []; ranges = []; in_catches = False
        for line in raw.decode("utf-8", "replace").splitlines():
            if line.startswith("  Class descriptor"):
                cls = line.split("'")[1] if "'" in line else None
                continue
            m = re.match(r"^\s+name\s+: '(.*)'", line)
            if m:
                if meth is not None and cls and any(cls.startswith(p) for p in prefixes):
                    issues += analyze(cls, meth, insns, ranges)
                meth = m.group(1); insns = []; ranges = []; in_catches = False
                continue
            if re.match(r"^\s+catches\s+:", line):
                in_catches = True
                continue
            if in_catches:
                r = RANGE.match(line)
                if r:
                    ranges.append((int(r.group(1), 16), int(r.group(2), 16)))
                continue
            if "|" in line:
                tail = line.split("|")[-1]
                if ": " not in tail:
                    continue
                head, rest = tail.split(": ", 1)
                try:
                    addr = int(head, 16)
                except ValueError:
                    continue
                bits = rest.split(None, 1)
                if bits:
                    insns.append((addr, bits[0], bits[1] if len(bits) > 1 else ""))
        if meth is not None and cls and any(cls.startswith(p) for p in prefixes):
            issues += analyze(cls, meth, insns, ranges)
    return issues


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    apk = sys.argv[1]
    dexdump = find_dexdump(sys.argv[3] if len(sys.argv) > 3 and sys.argv[2] == "--dexdump" else None)
    if not dexdump:
        raise SystemExit("dexdump not found (pass --dexdump PATH)")
    issues = check(apk, dexdump)
    own = own_try_types(apk, dexdump, ["Lapp/ping/Ev"])
    if not issues and not own:
        print("OK: no wide-register overflow, and no try-range type merge in the module's own classes")
        return 0
    for i in own:
        print("OWN " + i)
    for d, cls, meth, regs, line in issues:
        print("%s %s->%s registers=%d :: %s" % (d, cls, meth, regs, line))
    print("FAIL: %d wide-register overflow(s), %d try-range type merge(s) in own classes" % (len(issues), len(own)))
    return 1


if __name__ == "__main__":
    sys.exit(main())
