import http.client
import threading
import unittest
from unittest.mock import Mock

from luare import make_app_server


class HostTests(unittest.TestCase):
    def test_reject_nonlocal_before_dispatch(self):
        app = Mock()
        app.current_page.return_value = "ok"
        app.state.return_value = {}
        with make_app_server(app) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for path in ("/", "/api/state"):
                    with self.subTest(path=path):
                        conn = http.client.HTTPConnection(*server.server_address, timeout=3)
                        try:
                            conn.request("GET", path, headers={"Host": "foreign.invalid"})
                            self.assertEqual(conn.getresponse().status, 403)
                        finally:
                            conn.close()
                app.current_page.assert_not_called()
                app.state.assert_not_called()
            finally:
                server.shutdown()
                thread.join()
