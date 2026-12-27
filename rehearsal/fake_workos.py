"""The parts of WorkOS that sign-in uses, for the rehearsal only.

Whoever asks is signed in as the email in the login_hint, or as a new person.
Signing keys live only in memory.
"""

import base64
import hashlib
import json
import ssl
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PUBLIC = {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key())), "kid": "rehearsal", "use": "sig", "alg": "RS256"}
codes, alerts = {}, []


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, body=None, **headers):
        data = json.dumps(body).encode()
        self.send_response(status)
        for key, value in {"Content-Type": "application/json", "Content-Length": str(len(data)), **headers}.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlsplit(self.path)
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        if url.path.startswith("/sso/jwks/"):
            self.reply(200, {"keys": [PUBLIC]})
        elif url.path == "/user_management/authorize":
            code = uuid.uuid4().hex
            codes[code] = {**query, "email": self.headers.get("X-Rehearsal-Email", "")}
            self.reply(302, {}, Location=f"{query['redirect_uri']}?{urlencode({'code': code, 'state': query['state']})}")
        elif url.path == "/alerts":
            self.reply(200, alerts)
        else:
            self.reply(404, {"message": "not found"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/alerts":
            alerts.append(body["text"])
            return self.reply(200, {})
        if self.path != "/user_management/authenticate":
            return self.reply(404, {"message": "not found"})
        request = codes.pop(body.get("code"), None)
        verifier = str(body.get("code_verifier", "")).encode()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier).digest()).rstrip(b"=").decode()
        if request is None or challenge != request.get("code_challenge") or body.get("client_id") != request["client_id"]:
            return self.reply(400, {"error": "invalid_grant", "error_description": "bad code"})
        email, now = request["email"], int(time.time())
        user_id = "user_" + hashlib.sha256(email.encode()).hexdigest()[:26]
        token = jwt.encode({"iss": "https://signin.internal/", "sub": user_id, "sid": "session_" + uuid.uuid4().hex, "iat": now,
                            "exp": now + 300, "auth_time": now, "client_id": body["client_id"], "email": email,
                            "email_verified": not email.startswith("unverified")}, KEY, "RS256", {"kid": "rehearsal"})
        self.reply(200, {"access_token": token, "refresh_token": uuid.uuid4().hex, "authentication_method": "Password",
                         "user": {"object": "user", "id": user_id, "email": email, "email_verified": True, "first_name": None,
                                  "last_name": None, "profile_picture_url": None, "last_sign_in_at": None, "external_id": None,
                                  "metadata": {}, "locale": None, "created_at": "2026-01-01T00:00:00Z",
                                  "updated_at": "2026-01-01T00:00:00Z"}})

    def log_message(self, *_):
        pass


server = ThreadingHTTPServer(("0.0.0.0", 443), Handler)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain("/certs/signin.internal.pem", "/certs/signin.internal.key")
server.socket = context.wrap_socket(server.socket, server_side=True)
server.serve_forever()
