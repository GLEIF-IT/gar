#!/usr/bin/env python3
"""
List the Legal Entity (LE) credentials held by the group AID (issued TO it), or
check that one SAID is such a credential. Used by prepare-auth-credential.sh and
the create-*-auth-credential.sh scripts so the auth credential's `le` edge always
points at a real, saved, unrevoked LE credential.

Usage:
  le_credentials.py --name <keystore> --passcode <bran> --alias <group alias>
        -> one line per LE credential: "<said>\t<issuer alias or pre>\t<dt>\t<state>", newest first
  le_credentials.py ... --check <said>
        -> exit 0 if usable, else a reason on stderr and exit 1
"""
import argparse
import sys

from keri.app import connecting
from keri.app.cli.common import existing
from keri.vdr import credentialing

# Same directory (mounted at /scripts in the container).
from sent_exns import alias_of, credential_state

LE_SCHEMA = "ENPXp1vQzRF6JwIuS-mp2U8Uf1MoADoP_GqQ62VsDZWY"


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", "-n", required=True)
    p.add_argument("--base", "-b", default="")
    p.add_argument("--passcode", "-p", dest="bran", default=None)
    p.add_argument("--alias", "-a", required=True, help="alias of the group AID that holds the LE credential")
    p.add_argument("--check", default=None, metavar="SAID", help="only check this SAID")
    return p.parse_args()


def held_le_credentials(hby, rgy, org, pre):
    out = []
    for (said,), creder in rgy.reger.creds.getItemIter():
        sad = creder.sad
        attrs = sad.get("a") if isinstance(sad.get("a"), dict) else {}
        if sad.get("s") != LE_SCHEMA or attrs.get("i") != pre:
            continue
        saved = rgy.reger.saved.get(keys=(said,)) is not None
        state = credential_state(rgy.reger, said) if saved else "NOT saved (not validated here)"
        out.append({"said": said, "issuer": alias_of(hby, org, sad["i"]) or sad["i"],
                    "dt": attrs.get("dt", ""), "state": state,
                    "usable": saved and state.startswith("issued")})
    out.sort(key=lambda c: c["dt"], reverse=True)
    return out


def main():
    args = parse_args()
    hby = existing.setupHby(name=args.name, base=args.base, bran=args.bran)
    try:
        hab = hby.habByName(args.alias)
        if hab is None:
            print(f"alias {args.alias!r} not found in keystore {hby.name!r}", file=sys.stderr)
            return 2
        rgy = credentialing.Regery(hby=hby, name=hby.name, base=hby.base)
        try:
            creds = held_le_credentials(hby, rgy, connecting.Organizer(hby=hby), hab.pre)
        finally:
            rgy.close()

        if args.check:
            match = next((c for c in creds if c["said"] == args.check), None)
            if match and match["usable"]:
                return 0
            if args.check == hab.pre:
                why = "that is the group AID's own prefix, not a credential SAID"
            elif match:
                why = f"LE credential from {match['issuer']} is {match['state']}"
            else:
                why = "not an LE credential held by this group AID"
            print(f"{args.check}: {why}", file=sys.stderr)
            if creds:
                print("LE credentials held:", file=sys.stderr)
                for c in creds:
                    print(f"  {c['said']}  from {c['issuer']}  {c['dt'][:19]}  {c['state']}", file=sys.stderr)
            return 1

        for c in creds:
            print(f"{c['said']}\t{c['issuer']}\t{c['dt'][:19]}\t{c['state']}")
        return 0
    finally:
        hby.close()


if __name__ == "__main__":
    sys.exit(main())
