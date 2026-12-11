"""Stage 3: security headers, CSP, cookie flags, CORS, version disclosure,
error handling, TRACE. Isolated in-process app on a TEMP test DB; no real
data, no email. Does NOT print secrets/session values.
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

tmp = tempfile.mkdtemp(prefix="devconnect_hdr_")
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tmp, "test.db").replace("\\", "/")
os.environ["SECRET_KEY"] = "test-secret-key-not-real-0123456789abcdef"
os.environ["FLASK_ENV"] = "development"  # not 'testing' (keep Talisman+limiter); not 'production'
os.environ["FLASK_DEBUG"] = "0"
for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "REDIS_HOST", "DATABASE_URL_UNUSED"):
    os.environ[k] = os.environ.get(k, "")
os.environ["SMTP_HOST"] = ""
os.environ["SMTP_USER"] = ""
os.environ["SMTP_PASSWORD"] = ""

import app as appmod  # noqa: E402

app = appmod.app
app.config["TESTING"] = True

SECURITY_HEADERS = [
    "Content-Security-Policy", "Strict-Transport-Security", "X-Frame-Options",
    "X-Content-Type-Options", "Referrer-Policy", "Permissions-Policy",
    "X-XSS-Protection", "Cross-Origin-Opener-Policy", "Cross-Origin-Resource-Policy",
]
LEAK_HEADERS = ["Server", "X-Powered-By", "X-AspNet-Version", "X-Runtime", "X-Version"]
CORS_HEADERS = ["Access-Control-Allow-Origin", "Access-Control-Allow-Credentials", "Access-Control-Allow-Methods", "Access-Control-Allow-Headers"]


def cookie_flags(set_cookie_values):
    out = []
    for sc in set_cookie_values:
        # print ONLY attribute flags + name, never the value
        first = sc.split(";", 1)[0]
        name = first.split("=", 1)[0].strip() if "=" in first else first.strip()
        rest = sc.split(";")[1:]
        attrs = {a.split("=", 1)[0].strip().lower(): (a.split("=", 1)[1].strip() if "=" in a else "") for a in rest}
        out.append({
            "name": name,
            "HttpOnly": "httponly" in attrs,
            "Secure": "secure" in attrs,
            "SameSite": attrs.get("samesite", "(unset)"),
            "Path": attrs.get("path", "(unset)"),
        })
    return out


def main():
    c = app.test_client()

    for label, method, path, headers in [
        ("GET /", "GET", "/", {}),
        ("GET /login", "GET", "/login", {}),
        ("GET / CORS-evil", "GET", "/", {"Origin": "http://evil.example"}),
        ("GET /login CORS-evil", "GET", "/login", {"Origin": "http://evil.example"}),
    ]:
        r = c.open(path, method=method, headers=headers)
        print(f"\n=== {label} -> {r.status_code} {r.headers.get('Content-Type')} ===")
        hdrs = r.headers
        print("Security headers:")
        for h in SECURITY_HEADERS:
            print(f"  {h}: {hdrs.get(h, '(absent)')}")
        print("Leak headers:")
        for h in LEAK_HEADERS:
            print(f"  {h}: {hdrs.get(h, '(absent)')}")
        print("CORS headers:")
        for h in CORS_HEADERS:
            print(f"  {h}: {hdrs.get(h, '(absent)')}")
        sc = hdrs.get_all("Set-Cookie") or []
        print("Set-Cookie (flags only, value hidden):", cookie_flags(sc))

    # TRACE / OPTIONS probing
    print("\n=== method probing ===")
    for method in ["TRACE", "OPTIONS", "PUT", "DELETE"]:
        r = c.open("/", method=method)
        print(f"  {method} / -> {r.status_code}")

    # error handling: force 404/500
    print("\n=== error handling ===")
    r = c.open("/definitely-not-a-route-xyz", method="GET")
    body = r.get_data(as_text=True)
    print(f"  404 unknown route -> {r.status_code}; body_len={len(body)}; "
          f"leaks_trace={'Traceback' in body}; leaks_path={HERE.replace(chr(92),'/') in body.replace(chr(92),'/')}; "
          f"leaks_secret={'test-secret' in body}")
    # trigger 500 via invalid input on a form? just check 404 page + headers
    print("  404 Server:", r.headers.get("Server", "(absent)"))
    print("  404 CSP:", r.headers.get("Content-Security-Policy", "(absent)")[:60] + "...")


if __name__ == "__main__":
    main()
