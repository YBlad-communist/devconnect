"""Second-pass: concurrency race checks on isolated local instance.

Parallel requests to see if counters / one-time states can be cheated.
"""
import sys
import threading

sys.path.insert(0, __file__.rsplit("security_tests", 1)[0] + "security_tests")
import harness  # noqa: E402
import requests  # noqa: E402

appmod = harness.appmod
app = harness.app


def _csrf(session, base, path):
    return harness._csrf_from(session.get(base + path, timeout=5).text)


def concurrent(fn, n):
    barrier = threading.Barrier(n)
    results = []
    lock = threading.Lock()

    def wrap(i):
        barrier.wait()
        r = fn(i)
        with lock:
            results.append(r)

    ts = [threading.Thread(target=wrap, args=(i,)) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return results


def main():
    base, info = harness.start()
    A = requests.Session(); B = requests.Session(); Adm = requests.Session()
    harness.login(A, base, "userA"); harness.login(B, base, "userB"); harness.login(Adm, base, "admin")

    # create idea as A
    t = _csrf(A, base, "/idea/create")
    A.post(base + "/idea/create", data={"title": "race", "description": "d", "project_type": "other", "_csrf_token": t}, timeout=5)
    with app.app_context():
        idea = appmod.Idea.query.order_by(appmod.Idea.id.desc()).first()
        idea_id = idea.id
        author_id = idea.author_id
        # clear likes
        appmod.db.session.execute(appmod.db.text("DELETE FROM idea_likes")) if False else None
        appmod.db.session.commit()

    print("== race: parallel like on same idea by same user ==")
    csrf = _csrf(B, base, f"/idea/{idea_id}")
    N = 8
    res = concurrent(lambda i: B.post(base + f"/idea/{idea_id}/like", data={"_csrf_token": csrf}, timeout=10, allow_redirects=False).status_code, N)
    with app.app_context():
        idea = appmod.Idea.query.get(idea_id)
        count = idea.likes_count
        liked = appmod.db.session.query(appmod.db.func.count()).select_from(appmod.db.text("idea_likes")).scalar() if False else None
    print("statuses", sorted(res))
    print("likes_count after", count, "->", "OK" if count in (0, 1) else "RACE!")
    # parallel like toggling not asserted; count must not exceed 1 for a single user
    print("count<=1:", count <= 1)

    print("== race: parallel join on same idea by same user ==")
    csrf = _csrf(B, base, f"/idea/{idea_id}")
    res = concurrent(lambda i: B.post(base + f"/idea/{idea_id}/join", data={"_csrf_token": csrf, "message": "x"}, timeout=10, allow_redirects=False).status_code, N)
    with app.app_context():
        from sqlalchemy import func
        # count pending/approved requests for this user
        cnt = appmod.db.session.execute(
            appmod.db.text("SELECT COUNT(*) FROM idea_join_requests WHERE idea_id=:i AND user_id=:u"),
            {"i": idea_id, "u": appmod.User.query.filter_by(username="userB").first().id}).scalar()
    print("statuses", sorted(res))
    print("join_requests for user", cnt, "->", "OK" if cnt <= 1 else "RACE!")

    print("== race: parallel email-code use (known test code) ==")
    # build session in email-2fa state for userB
    E = requests.Session()
    e = E.get(base + "/login", timeout=5)
    ecsrf = harness._csrf_from(e.text)
    # insert known code via patched sender path: call /login first (sets 2fa), patched _generate... inserts known code
    E.post(base + "/login", data={"username": "userB", "password": "TestPassw0rd!x", "_csrf_token": ecsrf}, timeout=5)
    e2 = E.get(base + "/login/email-code", timeout=5)
    e2csrf = harness._csrf_from(e2.text) or ecsrf
    res = concurrent(lambda i: E.post(base + "/login/email-code", data={"code": "123456", "_csrf_token": e2csrf}, timeout=10, allow_redirects=False).status_code, N)
    print("statuses", sorted(res))
    print("note: same user concurrently; code is_used single-shot; can't easily assert per-response; check logged-in")
    print("final /notifications:", E.get(base + "/notifications", timeout=5).status_code)

    print("== race: parallel follow same target ==")
    csrf = _csrf(A, base, "/")
    res = concurrent(lambda i: A.post(base + "/user/userB/follow", data={"_csrf_token": csrf}, timeout=10, allow_redirects=False).status_code, N)
    print("statuses", sorted(res))

    print("== race: parallel admin set_role ==")
    at = _csrf(Adm, base, "/admin")
    uid = appmod.User.query.filter_by(username="userB").first().id
    res = concurrent(lambda i: Adm.post(base + f"/admin/set_role/{uid}", json={"role": "moderator"}, headers={"X-CSRFToken": at}, timeout=10, allow_redirects=False).status_code, N)
    print("statuses", sorted(res))


if __name__ == "__main__":
    main()
