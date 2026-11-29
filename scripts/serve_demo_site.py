"""Serve a small LOCAL test website on http://127.0.0.1:9100 so you can try a scan without scanning anyone else's site.

Run the scanner with ALLOW_PRIVATE_NETWORKS=true in .env (never in production), then scan http://127.0.0.1:9100/
"""
import sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from http.server import ThreadingHTTPServer  # noqa: E402

from tests.sites import SiteServer, realestate  # noqa: E402

if __name__ == "__main__":
    srv = SiteServer(realestate)
    srv.httpd.server_close()
    srv.httpd = ThreadingHTTPServer(("127.0.0.1", 9100), srv.httpd.RequestHandlerClass)
    srv.base = "http://127.0.0.1:9100/"
    srv.routes = realestate(srv.base)
    print("Demo site (real-estate example from the product spec): http://127.0.0.1:9100/  (Ctrl+C to stop)")
    try:
        srv.httpd.serve_forever()
    except KeyboardInterrupt:
        pass
