"""github_url strict host + https; github_username regex; URL quoting."""
import app


def test_normalize_github_url_accepts_real():
    assert app._normalize_github_url("github.com/foo").startswith("https://github.com/")
    assert app._normalize_github_url("https://github.com/foo/bar").startswith("https://github.com/foo/bar")
    assert app._normalize_github_url("https://www.github.com/foo").startswith("https://www.github.com/")
    assert app._normalize_github_url("http://github.com/foo") == ""  # https only


def test_normalize_github_url_rejects_bypasses():
    bad = [
        "https://github.com.evil.com/x",   # subdomain
        "https://evil.example/?github.com",  # 'github.com' in query
        "https://evil.example/#github.com",  # 'github.com' in fragment
        "https://evil.example/github.com",   # 'github.com' in path
        "github.com@evil.example",            # userinfo -> host=evil
        "https://evil.example@github.com",    # userinfo evil@ (rejected '@')
        "https://github.com@evil.example",    # host=evil
        "https://github.com\\@evil.example",  # backslash trick
        "//evil.example",                     # protocol-relative
        "evil.example",                       # other host
        "https://evil.example",               # other host
        "javascript:alert(1)",                # scheme
        "https://github.com.evil.com",        # not substring match
    ]
    for b in bad:
        assert app._normalize_github_url(b) == "", f"should reject {b!r} -> {app._normalize_github_url(b)!r}"


def test_valid_github_username():
    assert app._valid_github_username("octocat")
    assert app._valid_github_username("a-b-c9")
    assert not app._valid_github_username("x/..")          # path injection
    assert not app._valid_github_username("x/y")           # slash
    assert not app._valid_github_username("x?y")           # query
    assert not app._valid_github_username("x#y")           # fragment
    assert not app._valid_github_username("x@evil")        # @
    assert not app._valid_github_username("x y")           # space
    assert not app._valid_github_username("x;y")           # semicolon
    assert not app._valid_github_username("x.y")           # dot not allowed by GitHub
    assert not app._valid_github_username("_x")            # leading underscore
    assert not app._valid_github_username("")              # empty
    assert not app._valid_github_username("a" * 40)        # too long
    assert not app._valid_github_username("evil.example")  # not github user
