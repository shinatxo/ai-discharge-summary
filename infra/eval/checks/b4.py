# B4: the two expected-value parameters are plain Strings the role can read and cannot
# write, and the stack's own target matches this image. argv: <target>
import sys
sys.path.insert(0, "evals")
P = "ws7-setup b4"
def say(k, v): print(f"{P} {k}={v}", flush=True)
step = "start"
try:
    import ws7_manifest as wm
    import ws7_reserve as reserve
    import ws7_store as store
    from botocore.exceptions import ClientError
    target = sys.argv[1]
    ssm = store.build_client("ssm")
    step = "read"
    for name in ("pipeline", "v1"):
        got = ssm.get_parameter(Name="/discharge-eval/ws7/expected/" + name)["Parameter"]["Type"]
        say("type_" + name, got if got in ("String", "SecureString", "StringList") else "other")
    step = "match"
    cfg = reserve.load_config()
    try:
        wm.match_check(ssm, target, wm.runner_argv(target, cfg, preflight=False, batch="setup-b4"), cfg)
        say("match", "ok")
    except store.Stop as e:
        say("match", e.code if type(e.code) is str and e.code.startswith("ws7_") else "other")
    step = "write"
    try:
        ssm.put_parameter(Name="/discharge-eval/ws7/expected/" + target, Value="unset", Type="String",
                          Overwrite=False)
        say("put", "ALLOWED")
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code")
        say("put", "denied" if code == "AccessDeniedException" else
            "ALLOWED" if code == "ParameterAlreadyExists" else "other")
    say("result", "ok")
except BaseException:
    say("result", "failed_at_" + step)
    sys.exit(1)
