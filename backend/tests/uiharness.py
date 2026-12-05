"""Starts the real API (Flask + PostgreSQL), a static server for docs/ and the weather stand-in."""
import functools, http.server, os, threading
from werkzeug.serving import make_server

from tests.helpers import FakeWeather, SECRET, STAFF_CODE, make_app, reset_database

DOCS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "docs")


class Stack:
    def start(self):
        self.weather = FakeWeather()
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=DOCS)
        handler.log_message = lambda *a, **k: None
        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a): pass
        self.static = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=DOCS))
        self.web = f"http://127.0.0.1:{self.static.server_port}"
        self.db = reset_database()
        app = make_app(self.db, self.weather.url, ALLOWED_ORIGINS=self.web)
        self.api_server = make_server("127.0.0.1", 0, app, threaded=True)
        self.api = f"http://127.0.0.1:{self.api_server.server_port}"
        for srv in (self.static, self.api_server):
            threading.Thread(target=srv.serve_forever, daemon=True).start()
        return self

    def reset(self):
        self.db = reset_database()

    def stop(self):
        self.static.shutdown(); self.api_server.shutdown(); self.weather.stop()

    def new_page(self, browser_context):
        page = browser_context.new_page()
        page.route("**/config.js", lambda r: r.fulfill(
            content_type="application/javascript",
            body=f'window.APP_CONFIG = {{ API_BASE: "{self.api}" }};'))
        return page
