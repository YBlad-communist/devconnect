"""Safe internal redirects; reject open-redirect bypasses."""
import app


def test_safe_internal_path_accepts_internal():
    assert app._safe_internal_path("/x") == "/x"
    assert app._safe_internal_path("/x/y/z") == "/x/y/z"
    assert app._safe_internal_path("/x?a=b") == "/x?a=b"
    assert app._safe_internal_path("/") == "/"


def test_safe_internal_path_rejects_open_redirect():
    bad = [
        "//evil.example",            # protocol-relative
        "///evil.example",
        "/\\evil.example",           # backslash
        "\\evil.example",
        "http://evil.example",       # scheme
        "https://evil.example",
        "//evil.example/x",
        "/x\\@evil",                 # backslash + @
        "/x@evil",                   # @
        "/x:y",                      # ':'
        "/x://evil.example",         # ':'
        "/x:y@evil",                 # ':' + '@'
        "evil.example",              # no leading /
        "/\\",                       # backslash
        "javascript:alert(1)",       # scheme
        "//",                        # protocol-relative
        "/x?u=https://evil",         # ':' in query
        "/x#//evil",                 # fragment protocol-relative (still netloc-safe; '//' check on path) 
    ]
    # NOTE: '/x#//evil' -> path '/x', fragment '//evil'. It stays on our origin.
    # We only assert the truly dangerous ones are rejected:
    for b in bad:
        if b == "/x#//evil":
            continue
        assert app._safe_internal_path(b) is None, f"should reject {b!r} -> {app._safe_internal_path(b)!r}"


def test_set_language_external_referer_redirects_home():
    """Runtime: external referer must not redirect off-origin."""
    c = app.app.test_client()
    r = c.get("/lang/en", headers={"Referer": "http://evil.example/x"}, follow_redirects=False)
    loc = r.headers.get("Location", "")
    assert "evil.example" not in loc
