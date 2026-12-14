#!/usr/bin/env python3
"""
Read-only preflight for approving a QVI's delegated rotation with `kli delegate confirm`.

`delegate confirm` only shows a rotation whose prior KEL this keystore already
holds. If the QVI's key state is missing, its rotation lands in the out-of-order
escrow instead, confirm sits waiting forever, and anchor-seal.sh cannot verify
the event either. Every External GAR on the call needs the QVI's KEL, so run
this before the call and fix anything it reports.

It prints, without changing anything:

  1. the External group AID, its members and which one is yours;
  2. the QVI's current key state as held here (sn, SAID, thresholds, keys,
     next-key digests, witnesses), so the rotation you approve must be sn + 1;
  3. any delegated events for the QVI sitting in escrow right now. Loading the
     KEL with `kli oobi resolve --force` also drops the QVI's latest, already
     accepted rotation into the partially-signed escrow, and `delegate confirm`
     would offer that one first. Such an entry (s not above the current sn) is
     reported as stale; --clear-stale removes exactly those entries;
  4. whether the External AID's witness (where the request arrives) answers;
  5. the seal currently in scripts/anchor.json, since multisig-interact.sh
     anchors whatever is there.

Usage (normally via delegate-confirm-preflight.sh):
  delegate_confirm_preflight.py --name <keystore> --passcode <bran> [--alias "GLEIF External AID"]
                                [--delegate <QVI AID or contact alias>] [--anchor /scripts/anchor.json]
                                [--clear-stale] [--poll SECONDS] [--verbose]

Without --delegate it checks every AID delegated by the External AID that this keystore
holds key state for, plus any delegation request (dip or drt) waiting in escrow, which is
how a NEW QVI's inception shows up: it has no key state until it is approved.
"""
import argparse
import json
import os
import sys
import urllib.request

from hio.base import doing

from keri.app import connecting, delegating, indirecting, notifying
from keri.peer import exchanging
from keri.app.cli.common import existing
from keri.core import serdering
from keri.db import dbing


def kever_for(hby, pre):
    """Key state for pre or None. In keripy 1.1.44 hby.kevers only preloads this
    keystore's own AIDs; any other AID is loaded on item lookup, so `in` and
    .get() say nothing about it."""
    try:
        return hby.kevers[pre]
    except KeyError:
        return None


def pending(db, pre):
    """Delegated events for pre in the escrows delegate confirm reads (pses) and
    the one it does not (ooes). Returns a list of (escrow name, SerderKERI, remove)
    where remove() deletes that escrow entry (the event itself stays in the db)."""
    out = []
    for name, it, dele in (("partially-signed (confirm sees these)", db.getPseItemsNextIter(), db.delPse),
                           ("out-of-order (confirm does NOT see these)", db.getOoeItemIter(), db.delOoe)):
        for ekey, edig in it:
            epre, _ = dbing.splitKeySN(bytes(ekey))
            if epre.decode() != pre:
                continue
            raw = db.getEvt(dbing.dgKey(epre, bytes(edig)))
            if raw is not None:
                out.append((name, serdering.SerderKERI(raw=bytes(raw)),
                            lambda ekey=bytes(ekey), edig=bytes(edig), dele=dele: dele(ekey, edig)))
    return out


def poll_delegate(hby, seconds):
    """Pull delegation requests from the mailbox, as `kli delegate confirm` does, so a drt or dip
    the QVI just sent lands in escrow and shows up below. Only the /delegate topic: polling
    /multisig here would consume other members' proposals before multisig-join sees them."""
    notifier = notifying.Notifier(hby=hby)
    exc = exchanging.Exchanger(hby=hby, handlers=[])
    delegating.loadHandlers(hby=hby, exc=exc, notifier=notifier)
    mbx = indirecting.MailboxDirector(hby=hby, topics=["/delegate"], exc=exc)
    sys.stdout.write(f"Checking the /delegate mailbox for {seconds:.0f}s")
    sys.stdout.flush()

    class Tick(doing.Doer):
        def recur(self, tyme):
            sys.stdout.write(".")
            sys.stdout.flush()
            return False

    doing.Doist(limit=seconds, tock=0.03125, real=True).do(doers=[mbx, Tick(tock=1.0)])
    print()


def reachable(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status
    except Exception as ex:  # any failure is a failure for this purpose
        return str(ex)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--name", "-n", required=True)
    parser.add_argument("--base", "-b", default="")
    parser.add_argument("--passcode", "-p", dest="bran", default=None)
    parser.add_argument("--alias", default="GLEIF External AID", help="alias of the External group AID")
    parser.add_argument("--delegate", default=None, help="QVI AID or contact alias; default: every delegate of the External AID")
    parser.add_argument("--anchor", default="/scripts/anchor.json", help="anchor.json that multisig-interact.sh would use")
    parser.add_argument("--clear-stale", action="store_true",
                        help="remove escrow entries for events the QVI's key state already includes")
    parser.add_argument("--poll", type=float, default=15, metavar="SECONDS",
                        help="poll the /delegate mailbox first (default 15, 0 to skip)")
    parser.add_argument("--verbose", "-v", action="store_true", help="full key state for every delegate")
    args = parser.parse_args()

    hby = existing.setupHby(name=args.name, base=args.base, bran=args.bran)
    try:
        if args.poll:
            poll_delegate(hby, args.poll)
        return run(hby, args)
    finally:
        hby.close()


def short(pre):
    return f"{pre[:8]}…" if pre else "?"


def wit_urls(hby, wits):
    """{witness: [urls]} as held here. kli picks ONE witness at random for some queries
    (delegate confirm after anchoring a dip, ipex admit's TEL query) and crashes with
    'unable to find a valid endpoint for witness' when that one has no URL."""
    return {w: [loc.url for _, loc in hby.db.locs.getItemIter(keys=(w,))] for w in wits}


def requests_waiting(hby, ghab):
    """Delegated events (dip/drt) waiting in the escrow delegate confirm reads, for the External AID."""
    out = []
    for name, it in (("pse", hby.db.getPseItemsNextIter()), ("ooe", hby.db.getOoeItemIter())):
        for ekey, edig in it:
            epre, _ = dbing.splitKeySN(bytes(ekey))
            raw = hby.db.getEvt(dbing.dgKey(epre, bytes(edig)))
            if raw is None:
                continue
            s = serdering.SerderKERI(raw=bytes(raw))
            t = s.ked["t"]
            if t == "dip" and s.ked.get("di") == ghab.pre:
                out.append((name, s))
            elif t == "drt":
                k = kever_for(hby, s.pre)
                if k is not None and k.delegator == ghab.pre:
                    out.append((name, s))
    # Fully witnessed delegated events waiting for the delegator's seal (e.g. a drt that arrived
    # with its receipts through a witness OOBI). Keyed by dgKey "pre.dig"; confirm never reads it.
    with hby.db.env.begin(db=hby.db.pdes) as tx:
        for key, _ in tx.cursor():
            epre, _, edig = bytes(key).partition(b".")
            raw = hby.db.getEvt(dbing.dgKey(epre, edig))
            if raw is None:
                continue
            s = serdering.SerderKERI(raw=bytes(raw))
            if s.ked["t"] == "dip" and s.ked.get("di") == ghab.pre:
                out.append(("pdes", s))
            elif s.ked["t"] == "drt":
                k = kever_for(hby, s.pre)
                if k is not None and k.delegator == ghab.pre:
                    out.append(("pdes", s))
    return out


def stranded_next(hby, pre, kever):
    """Stored events of pre that follow the accepted key state (p == its SAID, s == sn+1)."""
    out = []
    start = f"{pre}.".encode()
    with hby.db.env.begin(db=hby.db.evts) as tx:
        cur = tx.cursor()
        if cur.set_range(start):
            for key, raw in cur:
                if not bytes(key).startswith(start):
                    break
                try:
                    s = serdering.SerderKERI(raw=bytes(raw))
                except Exception:
                    continue
                if s.sn == kever.sn + 1 and s.ked.get("p") == kever.serder.said:
                    out.append(s)
    return out


def pick_delegate(hby, org, ghab, want):
    """Resolve --delegate to one AID: an exact AID, an exact alias, a case-insensitive alias, or a
    unique alias substring / AID prefix among contacts and AIDs delegated by the External AID.
    Prints the candidates and returns None when it matches none or several."""
    cands = {c["id"]: c.get("alias") or "" for c in org.list()}
    dels = [keys[0] for keys, ksr in hby.db.states.getItemIter() if ksr.di == ghab.pre]
    dels += [s.pre for _, s in requests_waiting(hby, ghab) if s.pre not in dels]
    for d in dels:
        cands.setdefault(d, "")
    if want in cands or (len(want) == 44 and want[0] in "EDB"):
        return want
    low = want.lower()
    for test in (lambda p, a: a == want, lambda p, a: a.lower() == low,
                 lambda p, a: low in a.lower() or p.startswith(want)):
        hits = [p for p, a in cands.items() if test(p, a)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            print(f"FAIL: --delegate {want!r} matches {len(hits)} AIDs; give the AID or a fuller alias:")
            for p in hits:
                print(f"  {p}  {cands[p] or '(no alias)'}")
            return None
    print(f"FAIL: --delegate {want!r} matches no contact alias or delegated AID here. Known delegates:")
    for p in dels:
        print(f"  {p}  {cands[p] or '(no alias)'}")
    print("Pass the AID (or its first characters), or an alias from `./scripts/kli.sh contacts list`.")
    return None


def run(hby, args):
    passed = True
    org = connecting.Organizer(hby=hby)
    alias = lambda pre: (org.get(pre) or {}).get("alias") or "?"
    problems = []  # (level, text, fix or None)

    ghab = hby.habByName(args.alias)
    if ghab is None:
        print(f"FAIL: alias {args.alias!r} not found in keystore {args.name!r}")
        return 2

    # ---- 1. who we are
    print(f"External AID  {ghab.pre}  {args.alias!r}  sn {ghab.kever.sn}  kt {ghab.kever.tholder.sith}")
    for mid in ghab.smids:
        tag = "you" if ghab.mhab is not None and mid == ghab.mhab.pre else alias(mid)
        print(f"  member      {mid}  {tag}")
    for w, urls in wit_urls(hby, ghab.kever.wits).items():
        if not urls:
            print(f"  witness     {w}  FAIL no URL known")
            passed = False
        for url in urls:
            status = reachable(f"{url.rstrip('/')}/oobi/{w}/controller")
            ok = status == 200
            passed &= ok
            print(f"  witness     {w}  {'OK  ' if ok else 'FAIL'} {url} -> {status}")

    # ---- 2. what we are checking
    if args.delegate:
        pre = pick_delegate(hby, org, ghab, args.delegate)
        if pre is None:
            return 2
        delegates = [pre]
        print(f"\nChecking ONE delegate: {alias(pre)} {pre}")
    else:
        delegates = [keys[0] for keys, ksr in hby.db.states.getItemIter() if ksr.di == ghab.pre]
        print(f"\nChecking every AID delegated by the External AID that this keystore holds ({len(delegates)}),")
        print("plus any delegation request waiting in escrow. Pass --delegate <alias|AID> to check one.")

    # ---- 3. requests waiting for approval (what delegate confirm will offer)
    waiting = [(n, s) for n, s in requests_waiting(hby, ghab) if not args.delegate or s.pre in delegates]
    print("\nWaiting for approval")
    # a stale pdes entry (an event already accepted) is harmless leftover: don't list it
    waiting = [(n, s) for n, s in waiting
               if not (n == "pdes" and kever_for(hby, s.pre) is not None and s.sn <= kever_for(hby, s.pre).sn)]
    if not waiting:
        print("  nothing: `delegate confirm` has nothing to offer yet. If the QVI says it sent one, run again with")
        print("  --poll 60; if still nothing, their request did not reach the External witness mailbox.")
    for name, s in waiting:
        k = kever_for(hby, s.pre)
        stale = k is not None and s.sn <= k.sn
        kind = "NEW delegated AID" if s.ked["t"] == "dip" else "rotation"
        where = {"pse": "confirm sees it",
                 "pdes": "fully witnessed, waiting for our seal: confirm will NOT see it, anchor it by hand"}.get(
            name, "OUT OF ORDER: confirm will NOT see it")
        print(f"  {s.ked['t']} s={s.ked['s']:<3} {alias(s.pre):<12} {s.pre}  d={s.said}")
        print(f"         {kind}; {where}{'; STALE (already accepted)' if stale else ''}")
        if s.ked["t"] == "dip":
            urls = wit_urls(hby, [b.qb64 for b in s.berfers])
            known = sum(1 for u in urls.values() if u)
            if known < len(urls):
                problems.append(("WARN", f"{alias(s.pre)} {short(s.pre)}: URLs known for {known} of {len(urls)} of its "
                                 f"witnesses. delegate confirm anchors fine, then queries a random one of them and "
                                 f"crashes if it has no URL (the approval is already done by then).",
                                 "ask them for their witness OOBIs and run ./scripts/kli.sh oobi resolve --oobi <url> for each"))
        if name == "ooe" and not stale:
            passed = False
            have = "nothing" if k is None else f"only up to sn {k.sn}"
            problems.append(("FAIL", f"{alias(s.pre)} {short(s.pre)}: {s.ked['t']} s={s.ked['s']} is out of order (this "
                             f"keystore holds {have}); confirm will never show it.",
                             f"./scripts/kli.sh oobi resolve --force --oobi {(org.get(s.pre) or {}).get('oobi', '<OOBI URL>')}"))
        if name == "pdes" and not stale:
            passed = False
            problems.append(("FAIL", f"{alias(s.pre)} {short(s.pre)}: {s.ked['t']} s={s.ked['s']} is in the delegated "
                             f"escrow (pdes), which delegate confirm does not read. Read i/s/d back with the QVI, then "
                             f"anchor it by hand.",
                             f"./scripts/anchor-seal.sh {s.pre} {s.sn} {s.said}  then multisig-interact.sh "
                             f"(other member: multisig-join.sh); see docs/approving-qvi-rotation.md"))
        if stale and name != "pdes":
            if args.clear_stale:
                for n2, s2, remove in pending(hby.db, s.pre):
                    if s2.said == s.said:
                        remove()
                print("         removed from escrow (--clear-stale)")
            else:
                problems.append(("WARN", f"{alias(s.pre)} {short(s.pre)}: stale {s.ked['t']} s={s.ked['s']} in escrow; "
                                 f"confirm would offer it first (answer n).", "run this again with --clear-stale"))

    # ---- 4. one line per delegate
    print(f"\nDelegates held here\n  {'alias':<12} {'AID':<44}  {'sn':>3}  {'next':>4}  {'wit URLs':>8}  status")
    for pre in delegates:
        k = kever_for(hby, pre)
        if k is None:
            print(f"  {alias(pre):<12} {pre:<44}  {'-':>3}  {'-':>4}  {'-':>8}  FAIL no key state held")
            passed = False
            problems.append(("FAIL", f"{alias(pre)} {short(pre)}: no key state here, so its requests land out of order.",
                             f"./scripts/kli.sh oobi resolve --force --oobi {(org.get(pre) or {}).get('oobi', '<OOBI URL>')}"))
            continue
        status = "OK"
        if k.delegator != ghab.pre:
            status = f"FAIL delegator is {short(k.delegator)}"
            passed = False
        urls = wit_urls(hby, k.wits)
        known = sum(1 for u in urls.values() if u)
        print(f"  {alias(pre):<12} {pre:<44}  {k.sn:>3}  {k.sn + 1:>4x}  {known:>3} of {len(urls):<2}  {status}")
        waiting_saids = {w.said for _, w in waiting}
        for nxt in stranded_next(hby, pre, k):
            if nxt.said in waiting_saids:
                continue
            passed = False
            print(f"      FAIL {nxt.ked['t']} s={nxt.ked['s']} d={nxt.said} is stored here but in no escrow: confirm will not see it")
            problems.append(("FAIL", f"{alias(pre)} {short(pre)}: {nxt.ked['t']} s={nxt.ked['s']} is stored but dropped from "
                             f"escrow (its first-escrowed time is old, so it times out at once). Requeue it, then run "
                             f"confirm within the hour.",
                             f"./scripts/requeue-delegated.sh --pre {pre} --said {nxt.said} --apply"))
        if args.delegate or args.verbose:
            print(f"      last {k.serder.ked['t']}  SAID {k.serder.said}")
            print(f"      kt {k.tholder.sith!r}  keys    {', '.join(v.qb64 for v in k.verfers)}")
            print(f"      nt {k.ntholder.sith!r}  digests {', '.join(d.qb64 for d in k.ndigers)}")
            print(f"      toad {k.toader.num}  witnesses:")
            for w, u in urls.items():
                print(f"        {w}  {u[0] if u else 'NO URL'}")

    # ---- 5. anchor.json
    print(f"\nanchor.json (multisig-interact.sh anchors it as-is; only after anchor-seal.sh rewrote it):")
    if os.path.exists(args.anchor):
        with open(args.anchor) as f:
            seal = json.load(f)
        print(f"  i={seal.get('i')}  s={seal.get('s')}  d={seal.get('d')}  ({alias(seal.get('i')) if alias(seal.get('i')) != '?' else 'not a known contact'})")
    else:
        print("  (none)")

    # ---- 6. what to do
    if problems:
        print("\nTo fix")
        for level, text, fix in problems:
            print(f"  {level}  {text}")
            if fix:
                print(f"        fix: {fix}")

    print(f"\nresult: {'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
