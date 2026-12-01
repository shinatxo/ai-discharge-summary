# B5: real CloudWatch takes every metric name the job can publish for this target, with
# its dimension, EXCEPT RunOk, which no check ever publishes. The 21 breach names,
# NoBaseline and SpendGuardTrips are published at 1, so that each of their 23 alarms
# changes state; every other name at 0. argv: <target>
import datetime, sys
sys.path.insert(0, "evals")
P = "ws7-setup b5"
def say(k, v): print(f"{P} {k}={v}", flush=True)
step = "start"
try:
    import ws7_publish as publish
    import ws7_store as store
    from botocore.exceptions import ClientError
    target = sys.argv[1]
    cw = store.build_client("cloudwatch")
    names = sorted(publish.allowed_names(target) - {publish.RUN_OK})
    ones = {n for n in names if n.startswith("Breach")} | {publish.NO_BASELINE, "SpendGuardTrips"}
    if publish.RUN_OK in names or not ones <= set(names):
        raise RuntimeError
    step = "publish"
    publish.Publisher(target, cloudwatch=cw).put([(n, 1 if n in ones else 0) for n in names])
    say("published", len(names))
    say("at_one", len(ones))
    say("run_ok", "not_published")
    step = "probes"
    old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30)
    datum = {"MetricName": "Duplicate", "Value": 0.0, "Timestamp": old,
             "Dimensions": [{"Name": publish.DIMENSION, "Value": target}]}
    for name, space in (("other_namespace", "DischargeAssistant/EvalSetupDenied"), ("old_datapoint", publish.NAMESPACE)):
        try:
            cw.put_metric_data(Namespace=space, MetricData=[datum])
            say(name, "ACCEPTED")
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code")
            say(name, code if code in ("AccessDenied", "InvalidParameterValue", "InvalidParameterCombination")
                else "other")
    say("result", "ok")
except BaseException:
    say("result", "failed_at_" + step)
    sys.exit(1)
