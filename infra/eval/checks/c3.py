# C3: a duplicate delivery exits 0 and spends nothing. THE ONE CHECK THAT CAN SPEND: if the
# run did not find the seeded claim it would claim, reserve and generate. So ONE
# scheduled-time string, sys.argv[2], goes unchanged to the seed, to the second claim
# (which must raise Duplicate) and to the entrypoint, and the entrypoint is called only
# after the exact claim key has been listed and the second claim has been refused.
# THE AGE IS CHECKED AGAIN just before the entrypoint (a time checked once, at the seed,
# and used after the steps between): once the time is older than the start delay less
# 60 seconds the entrypoint is NOT called. Its own claim would refuse such a time before
# any reservation, so nothing would be spent, but the check would then fail for a
# reason that is not its own.
# argv: <target> <the scheduled time>
import json, os, sys
sys.path.insert(0, "evals")
P = "ws7-setup c3"
def say(k, v): print(f"{P} {k}={v}", flush=True)
step = "start"
try:
    import ws7_entry
    import ws7_ledger as wl
    import ws7_reserve as reserve
    import ws7_store as store
    target, when = sys.argv[1], sys.argv[2]
    cfg = reserve.load_config()
    st = store.Store(store.build_client("s3"), os.environ["WS7_BUCKET"], os.environ["WS7_BUCKET_OWNER"])
    step = "seed"
    try:
        wl.claim(st, cfg, target=target, mode=store.SCHEDULED, scheduled_time=when)
        say("seed", "created")
    except wl.Duplicate:
        say("seed", "found")
    step = "list"
    key = store.claim_key(target, store.SCHEDULED, wl.parse_scheduled_time(when))
    if st.list_keys(key) != [key]:
        say("listed", "NO")
        raise RuntimeError
    say("listed", "yes")
    step = "valid"
    if wl.claim_fault(json.loads(st.get(key)[0]), key=key, target=target, mode=store.SCHEDULED,
                      max_start_delay_s=cfg.max_start_delay_s) is not None:
        say("claim", "INVALID")
        raise RuntimeError
    say("claim", "valid")
    step = "second"
    try:
        wl.claim(st, cfg, target=target, mode=store.SCHEDULED, scheduled_time=when)
        say("second", "CLAIMED")
        raise RuntimeError
    except wl.Duplicate:
        say("second", "duplicate")
    step = "age"
    age = (store.read_clock(store.utc_now) - wl.parse_scheduled_time(when)).total_seconds()
    if age > cfg.max_start_delay_s - 60:
        say("age", "TOO_OLD")
        raise RuntimeError
    say("age", "in_time")
    step = "entry"
    code = ws7_entry.main(["scheduled", "--target", target, "--scheduled-time", when])
    say("exit", code if type(code) is int else "other")
    if code != 0:
        raise RuntimeError
    say("result", "ok")
except BaseException:
    say("result", "failed_at_" + step)
    sys.exit(1)
