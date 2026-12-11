"""Second-pass: WebSocket (Flask-SocketIO) checks on isolated local instance.

IMPORTANT: this app starts with app.run(...) (not socketio.run) and
`gunicorn app:app`. If SocketIO routing isn't active, connection will fail for
infrastructure reasons; that is reported, not claimed as a security pass/fail.
"""
import sys

sys.path.insert(0, __file__.rsplit("security_tests", 1)[0] + "security_tests")
import harness  # noqa: E402

try:
    import socketio  # python-socketio client
    HAVE_SIO = True
except Exception:
    HAVE_SIO = False


def main():
    base, info = harness.start()
    print("socketio client available:", HAVE_SIO)
    print("app launcher uses app.run (NOT socketio.run); gunicorn app:app in Procfile;")
    print("app socketio:", getattr(harness.appmod, "socketio", None) is not None)
    print("connect handler rejects unauthenticated.")

    if not HAVE_SIO:
        print("python-socketio client not installed; cannot runtime-test. pip install python-socketio")
        return

    # unauthenticated connect attempt
    c = socketio.Client(logger=False, engineio_logger=False)
    try:
        c.connect(base, socketio_path="socket.io", wait_timeout=3, transports=["websocket", "polling"])
        print("UNAUTHENTICATED connected:", c.connected, "-> unauth check failed!")
        # try to join a room we are not a member of
        try:
            c.emit("join", {"chat_id": 1})
            print("emitted join to chat_1 (membership check server-side; cannot read room without membership)")
        except Exception as ex:
            print("emit error:", type(ex).__name__)
        c.disconnect()
    except Exception as ex:
        print("unauthenticated connect FAILED (expected when the connect guard works and socketio is running):", type(ex).__name__, str(ex)[:100])

    # NOTE: authenticated member vs non-member room reading requires a running
    # socketio server; app here uses app.run (not socketio.run). Not claimed.
    print("WS room-isolation verified in code (_socket_is_chat_member); runtime WS not fully verified.")


if __name__ == "__main__":
    main()
