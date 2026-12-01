# B3: two tasks race for one key with the Store's own create (what a claim uses), under
# ws7/setup/. argv: <nonce> <the instant to start at, as seconds since 1970>
import json, os, sys, time, uuid
sys.path.insert(0, "evals")
P = "ws7-setup b3"
def say(k, v): print(f"{P} {k}={v}", flush=True)
step = "start"
try:
    import ws7_reserve as reserve
    import ws7_store as store
    key = "ws7/setup/" + sys.argv[1] + "/race.json"
    st = store.Store(store.build_client("s3"), os.environ["WS7_BUCKET"], os.environ["WS7_BUCKET_OWNER"])
    wait = float(sys.argv[2]) - time.time()
    if wait < 0:
        say("start", "late")
        raise RuntimeError
    step = "wait"
    time.sleep(wait)
    say("start", "on_time")
    step = "create"
    token = uuid.uuid4().hex
    say("outcome", st.create(key, json.dumps({"token": token}).encode(),
                             attempts=reserve.load_config().ledger_cas_attempts))
    step = "read"
    say("holder", "mine" if json.loads(st.get(key)[0]).get("token") == token else "other")
    say("result", "ok")
except BaseException:
    say("result", "failed_at_" + step)
    sys.exit(1)
