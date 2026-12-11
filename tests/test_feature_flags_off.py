def test_news_404_when_news_disabled(monkeypatch, client):
    import app as app_module
    app_module.app.config['FEATURES']['news'] = False
    try:
        assert client.get('/news').status_code == 404
    finally:
        app_module.app.config['FEATURES']['news'] = True


def test_dm_socket_join_and_typing_blocked_when_dm_disabled(monkeypatch):
    import backend.app.main as main

    old_dm = main.app.config['FEATURES'].get('dm', False)
    main.app.config['FEATURES']['dm'] = False
    try:
        monkeypatch.setattr(main, '_socket_is_chat_member', lambda chat_id: True)
        monkeypatch.setattr(main, '_socket_is_dm_disabled', lambda chat_id: not main.app.config['FEATURES'].get('dm', False))

        called = {'join': False, 'emit': False}
        monkeypatch.setattr(main, 'join_room', lambda room: called.__setitem__('join', True))
        monkeypatch.setattr(main, 'emit', lambda *a, **k: called.__setitem__('emit', True))

        main.handle_join({'chat_id': 1})
        main.handle_typing({'chat_id': 1})
        assert called == {'join': False, 'emit': False}
    finally:
        main.app.config['FEATURES']['dm'] = old_dm
