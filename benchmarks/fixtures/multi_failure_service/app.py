from http.server import BaseHTTPRequestHandler, HTTPServer
from service import settings
from service.render import orders_table

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = orders_table().encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

if __name__ == "__main__":
    HTTPServer(("127.0.0.1", settings.PORT), Handler).serve_forever()
