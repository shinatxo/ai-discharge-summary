# B6: the role's own message reaches the encrypted topic. One email. argv: <target>
import os, sys
sys.path.insert(0, "evals")
P = "ws7-setup b6"
def say(k, v): print(f"{P} {k}={v}", flush=True)
step = "start"
try:
    import ws7_publish as publish
    import ws7_store as store
    subject = "WS7 set-up check B6 - a test message, not an alert"
    step = "alert"
    publish.Publisher(sys.argv[1], sns=store.build_client("sns"),
                      topic=publish.topic_arn(os.environ.get("WS7_ALERT_TOPIC_ARN"))).alert(
        subject, subject + "\nsent by the eval task role, to show that its message is delivered and readable")
    say("alert", "sent")
    say("result", "ok")
except BaseException:
    say("result", "failed_at_" + step)
    sys.exit(1)
