"""Stage 0 recon: static route map from app.py (read-only, runs nothing).

Parses app.py with ast to list every @app.route, methods, guard decorators
(@login_required/@feature_required/@csrf_required/@limiter.limit), admin checks
(_mod_required/is_superadmin/is_moderator/is_admin/role/abort(403)), file
uploads (request.files) and SocketIO @socketio.on events.
"""
import ast
import sys

SRC = sys.argv[1] if len(sys.argv) > 1 else "app.py"


def dec_name(d):
    if isinstance(d, ast.Name):
        return d.id
    if isinstance(d, ast.Attribute):
        return d.attr
    if isinstance(d, ast.Call):
        f = d.func
        if isinstance(f, ast.Name):
            return f.id
        if isinstance(f, ast.Attribute):
            return f.attr
    return None


def main():
    src = open(SRC, encoding="utf-8").read()
    tree = ast.parse(src)

    socket_events = []
    routes = []

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        decos = node.decorator_list
        names = [dec_name(d) for d in decos]

        # SocketIO events
        for d in decos:
            if isinstance(d, ast.Call) and dec_name(d) in ("on", "event"):
                arg = d.args[0].value if d.args and isinstance(d.args[0], ast.Constant) else "?"
                socket_events.append((arg, node.name, node.lineno))

        app_routes = [d for d in decos if isinstance(d, ast.Call) and dec_name(d) == "route"]
        if not app_routes:
            continue

        body_src = ast.get_source_segment(src, node) or ""
        for r in app_routes:
            rule = r.args[0].value if r.args and isinstance(r.args[0], ast.Constant) else "?"
            methods = ["GET"]
            for kw in r.keywords:
                if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)):
                    methods = [e.value for e in kw.value.elts if isinstance(e, ast.Constant)]
            feature = []
            for d in decos:
                if isinstance(d, ast.Call) and dec_name(d) == "feature_required":
                    feature = [a.value for a in d.args if isinstance(a, ast.Constant)]
            limits = [ast.get_source_segment(src, d) for d in decos if dec_name(d) == "limit"]
            routes.append({
                "rule": rule,
                "methods": methods,
                "func": node.name,
                "line": node.lineno,
                "login_required": "login_required" in names,
                "csrf_required": "csrf_required" in names,
                "feature_required": feature,
                "limits": [l for l in limits if l],
                "mod_required": "_mod_required" in body_src,
                "is_superadmin": "is_superadmin" in body_src,
                "is_moderator": "is_moderator" in body_src,
                "is_admin_check": ("is_admin" in body_src) or ("role" in body_src and ("'admin'" in body_src or '"admin"' in body_src)),
                "abort403": "403" in body_src and ("abort(403" in body_src or ", 403" in body_src or ",403" in body_src),
                "file_upload": "request.files" in body_src,
                "admin_route": rule.startswith("/admin"),
            })

    routes.sort(key=lambda r: (r["rule"], r["func"]))

    print("# Route map (auto-generated)\n")
    print(f"Total `@app.route` registrations: **{len(routes)}**")
    print(f"SocketIO events: {len(socket_events)}\n")

    print("| Route | Methods | Login | CSRF | Feature | Admin/Mod | File | Limit | func:line |")
    print("|---|---|---|---|---|---|---|---|---|")
    for r in routes:
        admin = []
        if r["admin_route"]:
            admin.append("route")
        if r["mod_required"]:
            admin.append("_mod_required")
        if r["is_superadmin"]:
            admin.append("superadmin")
        if r["is_moderator"]:
            admin.append("moderator")
        if r["is_admin_check"]:
            admin.append("is_admin/role")
        if r["abort403"]:
            admin.append("403")
        print("| `{}` | {} | {} | {} | {} | {} | {} | {} | `{}:{}` |".format(
            r["rule"], ",".join(r["methods"]),
            "Y" if r["login_required"] else "-",
            "Y" if r["csrf_required"] else "-",
            ",".join(r["feature_required"]) or "-",
            ",".join(admin) or "-",
            "Y" if r["file_upload"] else "-",
            "; ".join(r["limits"]) or "-",
            r["func"], r["line"],
        ))

    print("\n## SocketIO events\n")
    for ev, fn, ln in sorted(socket_events):
        print(f"- `{ev}` -> `{fn}` (app.py:{ln})")


if __name__ == "__main__":
    main()
