#!/usr/bin/python3
"""Play nm-applet's side of the VPN auth-dialog protocol against
`nu-vpn auth-dialog`, with a fake stock dialog that records what it got.

    python3 tests/auth_dialog.py

Uses a throwaway config (XDG_CONFIG_HOME) and NU_VPN_FAKE_LOGIN, so nothing
signs in anywhere, and a dead session bus, so no notification pops up.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OURS = "11111111-2222-3333-4444-555555555555"
OTHER = "99999999-8888-7777-6666-555555555555"

# What nm-applet writes (connection_to_data in applet-vpn-request.c).
REQUEST = (b"DATA_KEY=gateway\nDATA_VAL=vpn.example.edu/portal:prelogin-cookie\n\n"
           b"DATA_KEY=protocol\nDATA_VAL=gp\n\n"
           b"SECRET_KEY=lasthost\nSECRET_VAL=vpn.example.edu\n\n"
           b"DONE\n\nQUIT\n\n")


def parse_answer(out):
    """nm-applet's parse: key, value, key, value... up to the first empty key."""
    lines, got = out.split("\n"), {}
    for i in range(0, len(lines) - 1, 2):
        if not lines[i]:
            break
        got[lines[i]] = lines[i + 1]
    return got


def main():
    failures = []

    def check(cond, what):
        print(("   PASS " if cond else "   FAIL ") + what)
        if not cond:
            failures.append(what)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "config/nu-vpn").mkdir(parents=True)
        cfg = tmp / "config/nu-vpn/config.ini"
        cfg.write_text(f"[vpn]\nuuid = {OURS}\n\n[login]\nusername = someone@example.edu\n")
        record = tmp / "stock.log"
        stock = tmp / "stock-dialog"
        stock.write_text(f"""#!/bin/sh
printf '%s\\n' "$@" > {record}.args
cat > {record}.stdin
printf 'cookie\\nstock-cookie\\ngateway\\nstock-gw\\n\\n\\n'
exit "${{STOCK_EXIT:-0}}"
""")
        stock.chmod(0o755)
        env = dict(os.environ, XDG_CONFIG_HOME=str(tmp / "config"), XDG_CACHE_HOME=str(tmp / "cache"),
                   XDG_DATA_HOME=str(tmp / "data"), DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent")

        def run(*argv, extra_env=None):
            p = subprocess.run([sys.executable, str(REPO / "nu-vpn"), "auth-dialog", "--fallback", str(stock),
                                *argv], input=REQUEST, capture_output=True, env=dict(env, **(extra_env or {})),
                               timeout=60)
            return p.returncode, p.stdout.decode(), p.stderr.decode()

        print("== another openconnect connection goes to the stock dialog, untouched")
        code, out, err = run("-u", OTHER, "-n", "Other VPN", "-s", "org.freedesktop.NetworkManager.openconnect",
                             "-i", "-t", "x-vpn-message:hello")
        check(code == 0 and parse_answer(out) == {"cookie": "stock-cookie", "gateway": "stock-gw"},
              "stock dialog's answer passed back")
        check(record.with_suffix(".log.args").read_text().split("\n")[:-1] ==
              ["-u", OTHER, "-n", "Other VPN", "-s", "org.freedesktop.NetworkManager.openconnect",
               "-i", "-t", "x-vpn-message:hello"], "stock dialog got nm-applet's exact arguments")
        check(record.with_suffix(".log.stdin").read_bytes() == REQUEST, "stock dialog got nm-applet's exact stdin")

        print("== stock dialog's cancel is passed back")
        code, out, err = run("-u", OTHER, "-n", "Other VPN", "-i", extra_env={"STOCK_EXIT": "1"})
        check(code == 1, "non-zero exit (nm-applet: cancelled)")

        print("== ours, round without interaction: answer 'none' at once")
        for f in record.parent.glob("stock.log.*"):
            f.unlink()
        code, out, err = run("-u", OURS, "-n", "Northeastern VPN", "-s", "org.freedesktop.NetworkManager.openconnect")
        check(code == 0 and parse_answer(out) == {}, "no secrets, exit 0")
        check(not record.with_suffix(".log.args").exists(), "stock dialog not run")

        print("== ours, interactive: nu-vpn's sign-in answers")
        code, out, err = run("-u", OURS, "-n", "Northeastern VPN", "-s", "org.freedesktop.NetworkManager.openconnect",
                             "-i", extra_env={"NU_VPN_FAKE_LOGIN": "1"})
        check(code == 0 and parse_answer(out) == {"cookie": "fake", "gateway": "https://127.0.0.1:9/",
                                                  "gwcert": "pin-sha256:fake"}, "cookie/gateway/gwcert on stdout")
        check(out == "cookie\nfake\ngateway\nhttps://127.0.0.1:9/\ngwcert\npin-sha256:fake\n\n\n",
              "nothing else on stdout")
        check(not record.with_suffix(".log.args").exists(), "stock dialog not run")

        print("== ours, sign-in fails: the stock dialog takes over")
        cfg.write_text(f"[vpn]\nuuid = {OURS}\n\n[login]\nusername =\n")       # -> "no username configured"
        code, out, err = run("-u", OURS, "-n", "Northeastern VPN", "-i")
        check(code == 0 and parse_answer(out) == {"cookie": "stock-cookie", "gateway": "stock-gw"},
              "stock dialog's answer passed back")
        check(record.with_suffix(".log.stdin").read_bytes() == REQUEST, "stock dialog got nm-applet's stdin")
        check("handing over" in err, "says why on stderr")

    print("\nALL PASS" if not failures else f"\n{len(failures)} FAILED: {failures}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
