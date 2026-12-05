import os, sys
from urllib.parse import parse_qsl, urlencode
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from crm_app import app as flask_app


class RestorePath:
    """Vercel reescribe /api/* hacia esta función; aquí se restituye la ruta original (?__p=/api/...)."""
    def __init__(self, wsgi):
        self.wsgi = wsgi

    def __call__(self, environ, start_response):
        qs = parse_qsl(environ.get("QUERY_STRING", ""), keep_blank_values=True)
        p = next((v for k, v in qs if k == "__p"), None)
        if p and p.startswith("/api/") and ":" not in p:
            environ["PATH_INFO"] = p
            environ["QUERY_STRING"] = urlencode([(k, v) for k, v in qs if k != "__p"])
        return self.wsgi(environ, start_response)


app = RestorePath(flask_app)  # Vercel ejecuta este objeto WSGI
