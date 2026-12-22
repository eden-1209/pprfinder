import http.client
import json
import socket
import threading
import time
from urllib.parse import urlsplit

import pytest

from paperfinder import viewer
from paperfinder.pipeline import Result
from paperfinder.policy import derive_policy
from paperfinder.sources.base import Paper


def make_result(title="Known Paper Title"):
    p = Paper(title=title, abstract="A" * 300, year=2024, venue="Journal <Test>",
              doi="10.1000/x", url="https://example.org/x", pdf_url="https://example.org/x.pdf",
              citations=5, source="fixture", is_oa=True)
    p.similarity = 0.8
    p.score = 0.9
    p.anchor_hits = 2
    p.components = {"relevance": 0.8, "impact": 0.5, "recency": 0.9}
    pol = derive_policy(2, 0.8, 0.9, [0.2, 0.5, 0.8, 0.9], set(), 20, "tfidf")
    return Result(query={"topic": "test topic", "retrieval_query": "test", "keyphrases": []},
                  policy=pol, papers=[p],
                  diagnostics={"sources": {}, "filters": {"short_abstract": 1},
                               "removed": {}, "after_filters": 1, "final": 1,
                               "embedder": "tfidf"})


def start_server(result, idle_timeout=30):
    server, token, url = viewer.make_server(result, idle_timeout=idle_timeout)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    return server, token, url, t


def request(port, method, path, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Host": host} if host else {}
    conn.request(method, path, headers=headers)
    resp = conn.getresponse()
    body = resp.read()
    hdrs = dict(resp.getheaders())
    conn.close()
    return resp.status, body, hdrs


def stop(server, thread):
    server.done_event.set()
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)


def test_page_escapes_titles():
    result = make_result(title='<script>alert("x")</script> Known & Title')
    server, token, url, thread = start_server(result)
    try:
        port = server.server_address[1]
        status, body, hdrs = request(port, "GET", f"/{token}/")
        assert status == 200
        text = body.decode()
        assert "Known &amp; Title" in text
        assert "<script>alert" not in text
        assert "&lt;script&gt;" in text
        assert hdrs["Cache-Control"] == "no-store"
        assert hdrs["X-Content-Type-Options"] == "nosniff"
        assert int(hdrs["Content-Length"]) == len(body)
        status, body, _ = request(port, "GET", f"/{token}/data.json")
        assert status == 200 and json.loads(body)["papers"][0]["title"].startswith("<script>")
        # token is injected via json.dumps
        assert f'var token = "{token}";' in text
    finally:
        stop(server, thread)


def test_wrong_path_404():
    server, token, url, thread = start_server(make_result())
    try:
        port = server.server_address[1]
        for path in ("/", f"/{'x' * 20}/", f"/{token[:-1]}/", "/data.json"):
            status, body, hdrs = request(port, "GET", path)
            assert status == 404
            assert b"Known" not in body
            assert hdrs["Cache-Control"] == "no-store"
    finally:
        stop(server, thread)


def test_foreign_host_403():
    server, token, url, thread = start_server(make_result())
    try:
        port = server.server_address[1]
        status, body, _ = request(port, "POST", f"/{token}/shutdown", host="evil.example")
        assert status == 403
        status, _, _ = request(port, "GET", f"/{token}/", host="evil.example")
        assert status == 403
        # the server stays alive after both foreign-host requests
        assert not server.done_event.is_set()
        status, body, _ = request(port, "GET", f"/{token}/", host=f"localhost:{port}")
        assert status == 200
        assert b"Known Paper Title" in body
        # GET shutdown is not allowed
        status, _, _ = request(port, "GET", f"/{token}/shutdown")
        assert status == 405
        assert not server.done_event.is_set()
    finally:
        stop(server, thread)


def test_post_shutdown(monkeypatch):
    opened = {}
    def fake_open(url):
        opened["url"] = url
        return True
    monkeypatch.setattr(viewer.webbrowser, "open", fake_open)
    result = make_result()
    t = threading.Thread(target=viewer.serve, args=(result, True, 30), daemon=True)
    t.start()
    for _ in range(100):
        if "url" in opened:
            break
        time.sleep(0.02)
    assert "url" in opened
    parts = urlsplit(opened["url"])
    token = parts.path.strip("/")
    port = parts.port
    assert parts.hostname == "127.0.0.1"
    status, body, _ = request(port, "POST", f"/{token}/shutdown")
    assert status == 200 and json.loads(body) == {"closed": True}
    t.join(timeout=5)
    assert not t.is_alive()
    with pytest.raises(OSError):
        request(port, "GET", f"/{token}/")


def test_idle_reap(monkeypatch):
    opened = {}
    monkeypatch.setattr(viewer.webbrowser, "open",
                        lambda url: opened.setdefault("url", url) or True)
    t = threading.Thread(target=viewer.serve, args=(make_result(), True, 0.3), daemon=True)
    t.start()
    for _ in range(100):
        if "url" in opened:
            break
        time.sleep(0.02)
    t.join(timeout=5)
    assert not t.is_alive()
    port = urlsplit(opened["url"]).port
    with pytest.raises(OSError):
        conn = socket.create_connection(("127.0.0.1", port), timeout=1)
        conn.close()
