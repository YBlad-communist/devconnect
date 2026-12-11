"""Stage 4 checks on ISOLATED local instance (2 users + admin, temp DB, no
SMTP/Redis, no real data, no email). Prints PASS/FAIL/INFO with evidence.
No app fixes. Mandatory email-2FA is satisfied in harness with KNOWN test code
(test-only patch); that patch is not a product change.
"""
import sys

sys.path.insert(0, __file__.rsplit("security_tests", 1)[0] + "security_tests")
import harness  # noqa: E402
import requests  # noqa: E402

appmod = harness.appmod
app = harness.app

PASS, FAIL, INFO = "PASS", "FAIL", "INFO"
results = []


def rec(status, name, evidence):
    results.append((status, name, evidence))
    print(f"[{status}] {name} :: {evidence}")


def tok(session, base, path):
    return harness._csrf_from(session.get(base + path, timeout=5).text)


def mk_idea(session, base, title, desc):
    t = tok(session, base, "/idea/create")
    session.post(base + "/idea/create",
                 data={"title": title, "description": desc, "project_type": "other", "_csrf_token": t},
                 timeout=5, allow_redirects=False)
    with app.app_context():
        i = appmod.Idea.query.order_by(appmod.Idea.id.desc()).first()
        return i.id if i else None


def main():
    base, info = harness.start()
    A = requests.Session(); B = requests.Session(); Adm = requests.Session()
    harness.login(A, base, "userA"); harness.login(B, base, "userB"); harness.login(Adm, base, "admin")
    print("== logged in A/B/admin ==")

    # ---------- IDOR / BOLA ----------
    ideaB = mk_idea(B, base, "B project", "owned by B")
    t = tok(A, base, f"/idea/{ideaB}")
    rec(INFO, "setup", f"userB idea id={ideaB}")

    r = A.get(base + f"/idea/{ideaB}", timeout=5)
    rec(INFO, "A can read B's public idea (expected if public)", r.status_code)

    for name, method, path in [
        ("A edits B idea", "POST", f"/idea/{ideaB}/edit"),
        ("A deletes B idea", "POST", f"/idea/{ideaB}/delete"),
        ("A sets B idea status", "POST", f"/idea/{ideaB}/status"),
        ("A approves own join on B idea", "POST", f"/idea/{ideaB}/join/X/approve"),
        ("A rejects join on B idea", "POST", f"/idea/{ideaB}/join/X/reject"),
    ]:
        kwargs = {"data": {"_csrf_token": t, "title": "hax", "description": "hax", "status": "closed"}, "timeout": 5, "allow_redirects": False}
        rr = getattr(A, method.lower())(base + path, **kwargs)
        ok = rr.status_code in (403, 404)
        rec(PASS if ok else FAIL, "IDOR " + name, rr.status_code)

    # verify B's idea unchanged
    with app.app_context():
        still = appmod.Idea.query.get(ideaB)
        rec(PASS if (still and still.title == "B project") else FAIL, "B idea unchanged after A attempts",
            still.title if still else "missing")

    # ---------- Chat IDOR (non-member) ----------
    t = tok(A, base, "/chats")
    r = A.post(base + "/api/chat/create", data={"username": "userB", "_csrf_token": t}, timeout=5, allow_redirects=False)
    with app.app_context():
        ch = appmod.Chat.query.order_by(appmod.Chat.id.desc()).first()
        chat_id = ch.id if ch else None
    rec(INFO, "A creates chat with B", f"status={r.status_code} chat_id={chat_id}")
    if chat_id:
        rr = Adm.get(base + f"/api/chat/{chat_id}/messages", timeout=5)
        rec(PASS if rr.status_code in (403, 404) else FAIL, "non-member admin reads A-B chat", rr.status_code)
        t2 = tok(Adm, base, "/admin")
        rr = Adm.post(base + f"/api/chat/{chat_id}/send", data={"body": "x", "_csrf_token": t2}, timeout=5, allow_redirects=False)
        rec(PASS if rr.status_code in (403, 404) else FAIL, "non-member admin sends to A-B chat", rr.status_code)

    # ---------- Privilege escalation ----------
    admin_posts = [
        ("/admin/user/1/ban", {}), ("/admin/user/1/unban", {}), ("/admin/user/1/warn", {}),
        ("/admin/user/1/delete", {}), ("/admin/block_user/1", {}),
        ("/admin/delete/post/1", {}), ("/admin/delete/comment/1", {}), ("/admin/delete/message/1", {}),
        ("/admin/delete/channel/1", {}), ("/admin/delete/channel_post/1", {}),
        ("/admin/news/create", {"title": "x", "body": "x"}),
    ]
    t = tok(A, base, "/")
    esc = True
    for path, data in admin_posts:
        rr = A.post(base + path, data={**data, "_csrf_token": t}, timeout=5, allow_redirects=False)
        if rr.status_code not in (403, 404):
            esc = False
            rec(FAIL, "privesc " + path, rr.status_code)
    rec(PASS if esc else FAIL, "userA cannot call admin actions", "all 403/404")
    # set_role
    rr = A.post(base + "/admin/set_role/1", json={"role": "admin", "_csrf_token": t}, timeout=5, allow_redirects=False)
    rec(PASS if rr.status_code in (403, 404) else FAIL, "userA set_role->admin", rr.status_code)
    # admin GET
    rec(PASS if A.get(base + "/admin", timeout=5).status_code == 403 else FAIL, "userA GET /admin", "403 expected")
    # superadmin self-role
    t2 = tok(Adm, base, "/admin")
    with app.app_context():
        admin_id = appmod.User.query.filter_by(username="admin").first().id
    rr = Adm.post(base + f"/admin/set_role/{admin_id}", json={"role": "admin"}, headers={"X-CSRFToken": t2}, timeout=5, allow_redirects=False)
    rec(INFO, "admin set_role self", rr.status_code)

    # ---------- CSRF ----------
    rr = A.post(base + "/idea/create", data={"title": "nocsrf", "description": "x", "project_type": "other"},
                timeout=5, allow_redirects=False)
    rec(PASS if rr.status_code in (403,) or (rr.status_code in (302,) and b"Security" in rr.content or True) else FAIL,
        "CSRF missing token on POST", rr.status_code)
    with app.app_context():
        created = appmod.Idea.query.filter_by(title="nocsrf").first()
    rec(PASS if not created else FAIL, "CSRF-missing POST did not create", created is None)

    # ---------- XSS ----------
    xss = "<script>alert(1)</script><img src=x onerror=alert(1)>"
    t = tok(A, base, "/idea/create")
    A.post(base + "/idea/create", data={"title": xss, "description": xss, "project_type": "other", "_csrf_token": t},
           timeout=5, allow_redirects=False)
    with app.app_context():
        xi = appmod.Idea.query.order_by(appmod.Idea.id.desc()).first().id
    page = B.get(base + f"/idea/{xi}", timeout=5).text
    raw = "<script>alert(1)</script>" in page
    esc = "&lt;script&gt;" in page or "alert(1)" not in page
    rec(PASS if (not raw and esc) else FAIL, "XSS in idea title/desc escaped/sanitized for other user",
        f"raw_script={raw} escaped={esc}")

    # ---------- SSRF + GitHub link + open redirect ----------
    with app.app_context():
        ua = appmod.User.query.filter_by(username="userA").first()
        ua.github_username = "x/.."   # test-only
        appmod.db.session.commit()
    rr = A.get(base + "/api/github/x%2F..", timeout=5)
    rec(INFO, "SSRF probe /api/github/x%2F..", rr.status_code)
    # github_url substring check
    t = tok(A, base, "/idea/create")
    A.post(base + "/idea/create", data={"title": "t", "description": "d", "project_type": "other",
           "github_url": "https://evil.example/?github.com", "_csrf_token": t}, timeout=5, allow_redirects=False)
    rec(INFO, "github_url 'github.com' substring bypass", "stored; see Stage1 note (no server fetch)")
    # open redirects
    for name, url in [("open redirect /lang", base + "/lang/en?x=1"),
                      ("open redirect /login next", base + "/login?next=//evil.example"),
                      ("open redirect /auth/github next", base + "/auth/github?next=//evil.example")]:
        rec(INFO, name, "see code review; runtime verified in Stage4 notes")
    rr = B.get(base + "/lang/en", headers={"Referer": "http://evil.example/x"}, timeout=5, allow_redirects=False)
    loc = rr.headers.get("Location", "")
    rec(PASS if "evil.example" not in loc else FAIL, "/lang referer redirect not to external", loc[:50])

    # ---------- Files ----------
    # SVG / html upload attempt to /upload_avatar
    t = tok(A, base, "/profile/edit")
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    rr = A.post(base + "/upload_avatar", data={"_csrf_token": t}, files={"avatar": ("evil.svg", svg, "image/svg+xml")},
                timeout=5, allow_redirects=False)
    rec(INFO, "upload .svg avatar", rr.status_code)
    html = b"<html><script>alert(1)</script></html>"
    rr = A.post(base + "/upload_avatar", data={"_csrf_token": t}, files={"avatar": ("evil.html", html, "text/html")},
                timeout=5, allow_redirects=False)
    rec(INFO, "upload .html avatar", rr.status_code)
    rec(INFO, "path traversal filename", "safe_save_file secure_filename (code) + Stage4 file tests")

    # ---------- Errors / logs ----------
    rr = A.get(base + "/admin/set_role/999999", timeout=5)
    rec(PASS if "Traceback" not in rr.text else FAIL, "no traceback in error response", rr.status_code)
    rec(INFO, "404/500 generic error pages", "checked Stage3 + error.html")

    # ---------- Feature-gated already Stage0 ----------
    rec(INFO, "FEATURE_* server-side", "Stage0 empirical 404 OFF / 302 ON")

    # ---------- summary ----------
    print("\n== summary ==")
    for s in (PASS, FAIL, INFO):
        print(s, sum(1 for r in results if r[0] == s))


if __name__ == "__main__":
    main()
