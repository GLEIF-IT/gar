#!/usr/bin/env python3
"""
Put a delegated event (a QVI's drt or dip) that this keystore already stores back into
the partially signed escrow, so `kli delegate confirm` offers it again.

Why: keripy 1.1.44 records the time an event was first escrowed only once (putDts is
idempotent). If a QVI's rotation first arrived days ago (e.g. out of order), every later
re-escrow still carries that old time, and the next escrow pass drops it as older than
TimeoutPSE (1 hour). The QVI can resend as often as they like: it vanishes before
`delegate confirm` sees it. This resets that time and re-processes the stored event
locally (no network), so it lands in the escrow fresh. Run `delegate confirm` within the hour.

Default is a dry run; --apply changes the keystore.

Usage (via requeue-delegated.sh):
  requeue_delegated.py --name <keystore> --passcode <bran> --alias <External alias>
                       --pre <delegate AID> --said <event SAID> [--apply]
"""
import argparse
import sys

from keri import kering
from keri.app.cli.common import existing
from keri.core import coring, eventing, parsing, serdering
from keri.db import dbing


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", "-n", required=True)
    p.add_argument("--base", "-b", default="")
    p.add_argument("--passcode", "-p", dest="bran", default=None)
    p.add_argument("--alias", "-a", required=True, help="alias of the External (delegator) AID")
    p.add_argument("--pre", required=True, help="the delegate's AID")
    p.add_argument("--said", required=True, help="SAID (d) of the drt/dip to requeue")
    p.add_argument("--apply", action="store_true", help="really change the keystore (default: dry run)")
    return p.parse_args()


def in_pse(db, pre, said):
    for ekey, edig in db.getPseItemsNextIter():
        epre, _ = dbing.splitKeySN(bytes(ekey))
        if epre.decode() == pre and bytes(edig).decode() == said:
            return True
    return False


def main():
    args = parse_args()
    hby = existing.setupHby(name=args.name, base=args.base, bran=args.bran)
    try:
        ghab = hby.habByName(args.alias)
        if ghab is None:
            print(f"alias {args.alias!r} not found", file=sys.stderr)
            return 2
        db = hby.db
        key = dbing.dgKey(args.pre.encode(), args.said.encode())
        raw = db.getEvt(key)
        if raw is None:
            print(f"FAIL: no event {args.said} for {args.pre} stored here. Resolve a witness OOBI of theirs first.")
            return 1
        serder = serdering.SerderKERI(raw=bytes(raw))
        ked = serder.ked
        if ked["t"] not in ("drt", "dip"):
            print(f"FAIL: {args.said} is a {ked['t']}, not a delegated rotation/inception")
            return 1

        kever = hby.kevers[args.pre] if args.pre in hby.kevers else None
        delegator = ked.get("di") if ked["t"] == "dip" else (kever.delegator if kever else None)
        if delegator != ghab.pre:
            print(f"FAIL: delegator is {delegator}, not {args.alias} ({ghab.pre})")
            return 1
        if ked["t"] == "drt":
            if kever is None or int(ked["s"], 16) != kever.sn + 1 or ked["p"] != kever.serder.said:
                have = "nothing" if kever is None else f"sn {kever.sn} {kever.serder.said}"
                print(f"FAIL: drt s={ked['s']} p={ked['p']} does not follow what we hold ({have}). "
                      f"Resolve a witness OOBI of theirs first.")
                return 1

        sigs = [bytes(s) for s in db.getSigs(key)]
        wigs = [bytes(w) for w in db.getWigs(key)]
        dts = db.getDts(key)
        print(f"{ked['t']} s={ked['s']} d={args.said} of {args.pre}")
        print(f"  signatures {len(sigs)}  witness receipts {len(wigs)}  "
              f"first escrowed {bytes(dts).decode() if dts else 'never'}")
        print(f"  in partially signed escrow (what confirm reads): {in_pse(db, args.pre, args.said)}")
        if not sigs:
            print("FAIL: no controller signatures stored for it; ask the QVI to resend.")
            return 1
        if not args.apply:
            print("dry run: re-run with --apply to reset its escrow time and requeue it")
            return 0

        msg = bytearray(serder.raw)
        msg.extend(coring.Counter(code=coring.CtrDex.ControllerIdxSigs, count=len(sigs)).qb64b)
        for s in sigs:
            msg.extend(s)
        if wigs:
            msg.extend(coring.Counter(code=coring.CtrDex.WitnessIdxSigs, count=len(wigs)).qb64b)
            for w in wigs:
                msg.extend(w)

        db.delDts(key)  # so the re-escrow below records now, not the first arrival
        kvy = eventing.Kevery(db=db, lax=False, local=False)
        try:
            parsing.Parser(kvy=kvy).parseOne(ims=msg)
        except kering.MissingDelegationError:
            pass  # expected: escrowed until we anchor it
        queued = in_pse(db, args.pre, args.said)
        dts = db.getDts(key)
        print(f"requeued: in partially signed escrow = {queued}, escrow time {bytes(dts).decode() if dts else '?'}")
        if not queued:
            print("FAIL: it did not land in the escrow; use the manual anchor route (anchor-seal.sh).")
            return 1
        print("Now run `kli delegate confirm` (with the other member) within the hour.")
        return 0
    finally:
        hby.close()


if __name__ == "__main__":
    sys.exit(main())
