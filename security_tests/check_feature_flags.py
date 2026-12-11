"""Stage 0: verify FEATURE_* flags disable server-side, not just hide buttons.

Runs an isolated in-process app instance on a TEMP test DB (no real data, no
email sent). Compares HTTP status with flag OFF vs ON for representative
routes. Read-only probes; no mutation of any real system.
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

tmp = tempfile.mkdtemp(prefix="devconnect_flagcheck_")
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tmp, "test.db").replace("\\", "/")
os.environ["TESTING"] = "1"
os.environ["SECRET_KEY"] = os.environ.get("SECRET_KEY", "test-secret-key-not-real-0123456789abcdef")
# do NOT use real SMTP
for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"):
    os.environ[k] = ""

# Probe: (feature, flag_name, method, path)
PROBES = [
    ("posts", "FEATURE_POSTS", "GET", "/feed"),
    ("posts", "FEATURE_POSTS", "POST", "/post/create"),
    ("posts", "FEATURE_POSTS", "GET", "/post/1"),
    ("news", "FEATURE_NEWS", "GET", "/news"),
    ("hashtags", "FEATURE_HASHTAGS", "GET", "/hashtag/test"),
    ("hashtags", "FEATURE_HASHTAGS", "GET", "/api/hashtags/trending"),
    ("dm", "FEATURE_DM", "POST", "/api/chat/create"),
    ("followers", "FEATURE_FOLLOWERS", "POST", "/user/someone/follow"),
    # FEATURE_AI removed (was no-op).
]

FLAGS = ["FEATURE_DM", "FEATURE_FOLLOWERS", "FEATURE_HASHTAGS", "FEATURE_POSTS", "FEATURE_NEWS"]


def build(all_on):
    for f in FLAGS:
        os.environ[f] = "1" if all_on else "0"
    # fresh import each time in a subprocess would be cleaner; here reset config
    import app as appmod
    appmod.app.config["FEATURES"].update({
        "dm": all_on, "followers": all_on,
        "hashtags": all_on, "posts": all_on, "news": all_on,
    })
    appmod.app.config["TESTING"] = True
    return appmod.app


def status(app, method, path):
    c = app.test_client()
    resp = c.open(path, method=method)
    return resp.status_code


def main():
    # app is a module singleton; capture OFF results BEFORE flipping flags ON.
    app_off = build(all_on=False)
    off_results = [status(app_off, method, path) for (_, _, method, path) in PROBES]

    app_on = build(all_on=True)
    on_results = [status(app_on, method, path) for (_, _, method, path) in PROBES]

    print("| feature | flag | method | path | OFF | ON | feature-gated server-side? |")
    print("|---|---|---|---|---|---|---|")
    for (feature, flag, method, path), off, on in zip(PROBES, off_results, on_results):
        # gated if OFF yields 404 while ON does not yield 404
        gated = (off == 404 and on != 404)
        print(f"| {feature} | {flag} | {method} | `{path}` | {off} | {on} | {'YES' if gated else 'NO'} |")

    print("\nNote: FEATURE_AI removed (was no-op; no `@feature_required('ai')`, no `features.ai`).")
    print("NOTE2: DM read/send endpoints are inspected separately in the report (grep `feature_required('dm')`).")


if __name__ == "__main__":
    main()
