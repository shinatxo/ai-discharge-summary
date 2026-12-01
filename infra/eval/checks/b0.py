# B0: in the task: the role, uid 10001, a writable temp folder, a read-only /app, arm64,
# the commit and the digest. Run as `python -c <this text>` in the eval task.
import os, platform, sys, tempfile
sys.path.insert(0, "evals")
P = "ws7-setup b0"
def say(k, v): print(f"{P} {k}={v}", flush=True)
step = "start"
try:
    import boto3
    import ws7_manifest as wm
    step = "identity"
    arn = boto3.client("sts", region_name="eu-west-2",
                       endpoint_url="https://sts.eu-west-2.amazonaws.com").get_caller_identity()["Arn"]
    parts = arn.split("/")
    say("role", parts[1] if len(parts) == 3 and ":assumed-role/" in arn else "other")
    say("uid", os.getuid())
    step = "tmp"
    with open(os.path.join(tempfile.mkdtemp(prefix="ws7-"), "probe"), "w") as f:
        f.write("x")
    say("tmp", "writable")
    step = "app"
    try:
        open("/app/ws7-setup-probe", "w").close()
        say("app", "WRITABLE")
    except OSError:
        say("app", "read_only")
    say("arch", platform.machine())
    step = "who"
    who = wm.identity(os.environ)
    say("commit", who.git_commit)
    say("digest", who.image_digest)
    say("hashseed", os.environ.get("PYTHONHASHSEED", "unset"))
    say("result", "ok")
except BaseException:
    say("result", "failed_at_" + step)
    sys.exit(1)
