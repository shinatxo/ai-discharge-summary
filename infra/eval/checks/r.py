# R: a bucket in another region. What real S3 answers, and that the job's store stops on
# it and writes nothing. argv: <the throwaway bucket>
import os, sys
sys.path.insert(0, "evals")
P = "ws7-setup r"
def say(k, v): print(f"{P} {k}={v}", flush=True)
step = "start"
try:
    import ws7_store as store
    from botocore.exceptions import ClientError
    owner = os.environ["WS7_BUCKET_OWNER"]
    st = store.Store(store.build_client("s3"), sys.argv[1], owner)
    step = "list"
    try:
        st.list_keys("ws7/setup/")
        say("list", "LISTED")
    except store.StoreError as e:
        say("list", e.code)
    step = "put"
    try:
        say("put", st.put_if_absent("ws7/setup/r-probe.json", b"{}")[0].upper())
    except store.StoreError as e:
        say("put", e.code)
    step = "raw"
    try:
        store.build_client("s3").list_objects_v2(Bucket=sys.argv[1], Prefix="ws7/setup/", ExpectedBucketOwner=owner)
        say("raw_status", "ANSWERED")
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code")
        say("raw_status", int(e.response["ResponseMetadata"]["HTTPStatusCode"]))
        say("raw_code", code if type(code) is str and code.isalnum() else "other")
    say("result", "ok")
except BaseException:
    say("result", "failed_at_" + step)
    sys.exit(1)
