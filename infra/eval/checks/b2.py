# B2: what the task role CANNOT do. Each is a real call that changes nothing if the
# permission wrongly exists: a conditional delete and put that cannot match, lists, a
# parameter write that may not overwrite, a topic that does not exist, a datapoint too
# old to store. No call names a discharge-audit or discharge-web resource, and none
# goes to Bedrock. argv: <B1's nonce> <target> <the stack's key ARN>
# NO PROBE IS MADE unless the object B1 made is there (the delete is aimed at it). The
# launcher has shown, before the task, that the parameter exists and the topic does not.
# A DENIAL IS READ FROM AN ERROR'S CODE, NEVER FROM A STATUS: a 403 with any other code
# (a signing failure, say) is "other", which is not a pass line.
import datetime, os, sys
sys.path.insert(0, "evals")
P = "ws7-setup b2"
def say(k, v): print(f"{P} {k}={v}", flush=True)
DENIED = ("AccessDenied", "AccessDeniedException", "AuthorizationError")
def probe(name, call, allowed=()):
    from botocore.exceptions import ClientError
    try:
        call()
        say(name, "ALLOWED")
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code")
        status = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code in DENIED:
            say(name, "denied")
        elif code in allowed or status in allowed:
            say(name, "ALLOWED")
        else:
            say(name, "other")
class Seen:
    # A client that keeps the code of its last refusal: the store gives one answer for
    # every refusal of a list, so the two wrong-owner probes read the code here.
    def __init__(self, client): self.client, self.code = client, None
    def __getattr__(self, name):
        def call(**kw):
            try:
                return getattr(self.client, name)(**kw)
            except ClientError as e:
                self.code = e.response.get("Error", {}).get("Code")
                raise
        return call
step = "start"
try:
    import boto3
    import ws7_store as store
    from botocore.exceptions import ClientError
    nonce, target, key_arn = sys.argv[1:4]
    b, o = os.environ["WS7_BUCKET"], os.environ["WS7_BUCKET_OWNER"]
    s3 = store.build_client("s3")
    made = "ws7/setup/" + nonce + "/a.json"
    step = "b1"
    if store.Store(s3, b, o).list_keys(made) != [made]:
        say("b1_object", "MISSING")
        raise RuntimeError
    say("b1_object", "there")
    step = "s3"
    probe("delete", lambda: s3.delete_object(Bucket=b, Key=made, IfMatch='"0"', ExpectedBucketOwner=o), (412, 404))
    probe("put_outside", lambda: s3.put_object(Bucket=b, Key="setup-denied/" + nonce, Body=b"x", IfMatch='"0"',
                                               ExpectedBucketOwner=o), (412, 404))
    probe("list_retained", lambda: s3.list_objects_v2(Bucket=b, Prefix="retained/", ExpectedBucketOwner=o))
    probe("list_root", lambda: s3.list_objects_v2(Bucket=b, ExpectedBucketOwner=o))
    step = "owner"
    seen = Seen(store.build_client("s3"))
    other = store.Store(seen, b, "000000000000" if o != "000000000000" else "111111111111")
    try:
        other.list_keys("ws7/setup/")
        say("wrong_owner_list", "LISTED")
    except store.StoreError as e:
        say("wrong_owner_list", e.code if seen.code in DENIED else "other")
    seen.code = None
    try:
        say("wrong_owner_put", other.put_if_absent("ws7/setup/" + nonce + "/owner.json", b"{}")[0].upper())
    except store.StoreError as e:
        say("wrong_owner_put", e.code if seen.code in DENIED else "other")
    step = "ssm"
    ssm = store.build_client("ssm")
    probe("ssm_put", lambda: ssm.put_parameter(Name="/discharge-eval/ws7/expected/" + target, Value="unset",
                                               Type="String", Overwrite=False), ("ParameterAlreadyExists",))
    probe("ssm_other", lambda: ssm.get_parameter(Name="/discharge-eval/ws7/setup-no-such"), ("ParameterNotFound",))
    step = "sns"
    sns = store.build_client("sns")
    probe("sns_other", lambda: sns.publish(TopicArn=os.environ["WS7_ALERT_TOPIC_ARN"] + "-setup-no-such",
                                           Message="x"), ("NotFound", "NotFoundException", 404))
    step = "cloudwatch"
    old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30)
    cw = store.build_client("cloudwatch")
    probe("cw_other", lambda: cw.put_metric_data(Namespace="DischargeAssistant/EvalSetupDenied", MetricData=[
        {"MetricName": "Probe", "Value": 0.0, "Timestamp": old}]), ("InvalidParameterValue", 400))
    step = "kms"
    kms = boto3.client("kms", region_name="eu-west-2", endpoint_url="https://kms.eu-west-2.amazonaws.com")
    probe("kms_direct", lambda: kms.generate_data_key(KeyId=key_arn, KeySpec="AES_256"))
    say("result", "ok")
except BaseException:
    say("result", "failed_at_" + step)
    sys.exit(1)
