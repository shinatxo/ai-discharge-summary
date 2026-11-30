# B1: real S3 through the image's own Store, under ws7/setup/<nonce>/ only.
import os, sys
sys.path.insert(0, "evals")
P = "ws7-setup b1"
def say(k, v): print(f"{P} {k}={v}", flush=True)
step = "start"
try:
    import ws7_store as store
    from botocore.exceptions import ClientError
    p = "ws7/setup/" + sys.argv[1] + "/"
    client = store.build_client("s3")
    st = store.Store(client, os.environ["WS7_BUCKET"], os.environ["WS7_BUCKET_OWNER"])
    step = "create"
    say("create", st.put_if_absent(p + "a.json", b'{"n": 1}')[0])
    say("again", st.put_if_absent(p + "a.json", b'{"n": 2}')[0])
    step = "get"
    body, etag = st.get(p + "a.json")
    say("body", "first" if body == b'{"n": 1}' else "OTHER")
    step = "if_match"
    say("if_match", st.put_if_match(p + "a.json", b'{"n": 3}', etag)[0])
    say("stale", st.put_if_match(p + "a.json", b'{"n": 4}', etag)[0])
    step = "missing"
    try:
        say("missing", st.put_if_match(p + "none.json", b"{}", etag)[0])
    except store.StoreError as e:
        say("missing", e.code)
    step = "raw"
    try:
        client.get_object(Bucket=st.bucket, Key=p + "none.json", ExpectedBucketOwner=st.owner)
        say("raw_missing", "FOUND")
    except ClientError as e:
        say("raw_missing", int(e.response["ResponseMetadata"]["HTTPStatusCode"]))
    step = "md"
    say("md", st.put_if_absent(p + "r.md", b"# set-up check\n", kind=store.MARKDOWN_TYPE)[0])
    say("listed", len(st.list_keys(p)))
    say("result", "ok")
except BaseException:
    say("result", "failed_at_" + step)
    sys.exit(1)
