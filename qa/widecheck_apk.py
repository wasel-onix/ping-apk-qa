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

METHOD = re.compile(r"^\s+name\s+: '(.*)'")
REGS = re.compile(r"^\s+registers\s+: (\d+)")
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


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    apk = sys.argv[1]
    dexdump = find_dexdump(sys.argv[3] if len(sys.argv) > 3 and sys.argv[2] == "--dexdump" else None)
    if not dexdump:
        raise SystemExit("dexdump not found (pass --dexdump PATH)")
    issues = check(apk, dexdump)
    if not issues:
        print("OK: no wide-register overflow in %s" % apk)
        return 0
    for d, cls, meth, regs, line in issues:
        print("%s %s->%s registers=%d :: %s" % (d, cls, meth, regs, line))
    print("FAIL: %d wide-register overflow(s)" % len(issues))
    return 1


if __name__ == "__main__":
    sys.exit(main())
