#!/usr/bin/env python3
"""
Find the most recent IPEX grant this keystore has RECEIVED for a credential of a
given schema (default: the vLEI Legal Entity schema), addressed to the group AID.

Prints a summary to stderr and, on stdout, one line: "<grant SAID> <grant dt>",
which admit-le-credential.sh feeds to `kli ipex admit --said ... --time ...`.
Every member derives the same pair from the same grant, so their admits match.

Usage (normally via admit-le-credential.sh or last-grant.sh):
  last_grant.py --name <keystore> --passcode <bran> --alias <group alias>
                [--schema SAID] [--poll SECONDS, default 15] [--json]

Exit codes: 0 found, 1 no matching grant, 2 alias not found.
"""
import argparse
import contextlib
import json
import sys

from keri.app import connecting
from keri.app.cli.common import existing

# Same directory (mounted at /scripts in the container).
from sent_exns import get_exn, iter_exns, iter_serders, poll, who

LE_SCHEMA = "ENPXp1vQzRF6JwIuS-mp2U8Uf1MoADoP_GqQ62VsDZWY"


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", "-n", required=True)
    p.add_argument("--base", "-b", default="")
    p.add_argument("--passcode", "-p", dest="bran", default=None)
    p.add_argument("--alias", "-a", required=True, help="alias of the receiving (group) AID")
    p.add_argument("--schema", "-s", default=LE_SCHEMA, help=f"credential schema SAID (default LE: {LE_SCHEMA})")
    p.add_argument("--poll", type=float, default=15, metavar="SECONDS",
                   help="poll your mailboxes for this long first (default 15, 0 to skip)")
    p.add_argument("--json", "-j", action="store_true", help="print the grant record as JSON on stdout")
    return p.parse_args()


def find_grants(hby, recipient, schema, source=None):
    """All received /ipex/grant exns to recipient embedding a credential of schema, oldest first.

    source: an iterable of (said, serder); default the accepted exn table.
    """
    out = []
    for said, serder in (source if source is not None else iter_exns(hby.db)):
        ked = serder.ked
        if ked.get("r") != "/ipex/grant" or ked.get("i") in hby.prefixes:
            continue
        attrs = ked.get("a") if isinstance(ked.get("a"), dict) else {}
        if (attrs.get("i") or ked.get("rp")) != recipient:
            continue
        acdc = (ked.get("e") or {}).get("acdc")
        if not isinstance(acdc, dict) or acdc.get("s") != schema:
            continue
        out.append(serder)
    out.sort(key=lambda s: s.ked.get("dt", ""))
    return out


def main():
    args = parse_args()
    hby = existing.setupHby(name=args.name, base=args.base, bran=args.bran)
    try:
        hab = hby.habByName(args.alias)
        if hab is None:
            print(f"alias {args.alias!r} not found in keystore {hby.name!r}", file=sys.stderr)
            return 2
        if args.poll:
            with contextlib.redirect_stdout(sys.stderr):  # keep stdout for the result line
                poll(hby, args.poll)

        org = connecting.Organizer(hby=hby)
        grants = find_grants(hby, hab.pre, args.schema)
        newest = grants[-1].ked.get("dt", "") if grants else ""
        # A grant whose signatures could not be verified (e.g. the sender rotated and our copy
        # of its KEL is behind) sits in the partially signed exn escrow, not in db.exns.
        stuck = [s for s in find_grants(hby, hab.pre, args.schema, iter_serders(hby.db, hby.db.epse))
                 if s.ked.get("dt", "") > newest]
        for s in stuck:
            print(f"WARNING: newer grant {s.said} ({s.ked.get('dt')}) from {who(hby, org, s.ked['i'])} is "
                  f"ESCROWED, not accepted: its signatures did not verify. Usually our copy of the sender's "
                  f"KEL is behind: resolve their OOBI / query their KEL, then poll again.", file=sys.stderr)
        if not grants:
            print(f"no /ipex/grant for schema {args.schema} to {args.alias} ({hab.pre}) in this keystore"
                  f"{' (try a longer --poll, e.g. 60)' if args.poll else ' (try --poll 30)'}", file=sys.stderr)
            return 1

        g = grants[-1]
        ked = g.ked
        acdc = ked["e"]["acdc"]
        attrs = acdc.get("a") if isinstance(acdc.get("a"), dict) else {}
        reply = hby.db.erpy.get(keys=(g.said,))
        admit = None
        if reply is not None:
            r = get_exn(hby.db, reply.qb64)
            admit = {"said": reply.qb64, "route": r.ked["r"] if r else None, "dt": r.ked.get("dt") if r else None}
        held = _cred_held(hby, acdc.get("d"))

        rec = {"grant": g.said, "dt": ked.get("dt"), "from": ked["i"], "credential": acdc.get("d"),
               "issuee": attrs.get("i"), "lei": attrs.get("LEI"), "admit": admit,
               "credential_saved": held, "grants_seen": len(grants)}

        e = sys.stderr
        print(f"Latest grant ({len(grants)} matching seen):", file=e)
        print(f"  grant       {g.said}", file=e)
        print(f"  dt          {ked.get('dt')}", file=e)
        print(f"  from        {who(hby, org, ked['i'])}", file=e)
        print(f"  credential  {acdc.get('d')}", file=e)
        if attrs.get("LEI"):
            print(f"  LEI         {attrs['LEI']}", file=e)
        if admit:
            print(f"  ALREADY ADMITTED: {admit['route']} {(admit['dt'] or '')[:19]} {admit['said']}", file=e)
        elif held:
            print("  credential already saved in this keystore (admit may be in progress)", file=e)

        if args.json:
            print(json.dumps(rec))
        else:
            print(f"{g.said} {ked.get('dt')}")
        return 0
    finally:
        hby.close()


def _cred_held(hby, said):
    from keri.vdr import credentialing
    rgy = credentialing.Regery(hby=hby, name=hby.name, base=hby.base)
    try:
        return rgy.reger.creds.get(keys=(said,)) is not None
    finally:
        rgy.close()


if __name__ == "__main__":
    sys.exit(main())
