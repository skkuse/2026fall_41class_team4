"""Run the SKKU MAP visitor interface and read-only API."""

import argparse
import asyncio
from contextlib import closing, suppress
from functools import lru_cache
from http.server import SimpleHTTPRequestHandler
from ipaddress import IPv4Address, IPv4Network
import json
import logging
from mimetypes import guess_type
from pathlib import Path
import re
import sqlite3
import ssl
from urllib.parse import parse_qs, unquote, urlsplit

from discovery_export import discovery_data, discovery_script
from campus_dining import today_menu
from visitor_ai import AI_CONFIG, ai_status
from visitor_repository import DATABASE, ROOT, campus_map, dataset, get_place, open_database, restaurant_places
from visitor_routes import route
from visitor_service import search, tour
from http_response import response_body
from local_server import LoopbackHTTPServer
from skku_map_backups import daily_snapshot

WEB = ROOT / "campus_map"
LOGGER = logging.getLogger("skku_map.visitor")
PUBLIC_TYPES = {".html", ".css", ".js", ".svg", ".webp", ".png", ".jpg", ".jpeg"}
BUNDLED_PAGES = {"index.html", "gps-test.html"}
INTERNAL_NETWORKS = tuple(IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10"))


def is_internal_address(value):
    try:
        address = IPv4Address(value)
    except ValueError:
        return False
    return any(address in network for network in INTERNAL_NETWORKS)

STYLESHEET = re.compile(rb'<link rel="stylesheet" href="([\w./-]+\.css)">')
DEFERRED_SCRIPT = re.compile(rb'<script defer src="([\w./-]+\.js)"></script>')


class VisitorHTTPServer(LoopbackHTTPServer):
    request_queue_size = 128


class SnapshotChanged(sqlite3.OperationalError):
    pass


@lru_cache(maxsize=4)
def live_discovery(db_path, revision):
    with closing(open_database(db_path)) as db:
        db.execute("BEGIN")
        if dataset(db)["source_manifest_sha256"] != revision:
            raise SnapshotChanged("자료가 갱신됐습니다.")
        return discovery_script(discovery_data(db, DATABASE.parent))


def current_discovery(db_path):
    for _ in range(3):
        with closing(open_database(db_path)) as db:
            revision = dataset(db)["source_manifest_sha256"]
        try:
            return live_discovery(db_path, revision)
        except SnapshotChanged:
            continue
    raise SnapshotChanged("자료가 갱신 중입니다.")


def render_page(asset, db_path):
    template = asset.read_bytes()
    assets = tuple(WEB / match.decode("ascii") for pattern in (STYLESHEET, DEFERRED_SCRIPT)
                   for match in pattern.findall(template))
    versions = tuple((path, path.stat().st_mtime_ns) for path in assets)
    discovery = current_discovery(db_path) if asset.name == "index.html" else None
    return bundle_page(template, versions, discovery)


@lru_cache(maxsize=3)
def bundle_page(template, versions, discovery):
    resources = {path.relative_to(WEB).as_posix().encode("ascii"): path.read_bytes()
                 for path, _ in versions}
    if discovery is not None:
        resources[b"discovery-data.js"] = discovery

    def style(match):
        name = match[1]
        css = resources[name]
        if name == b"vendor/leaflet/leaflet.css":
            css = css.replace(b"url(images/", b"url(vendor/leaflet/images/")
        return b"<style>" + css + b"</style>"

    scripts = []
    for name in DEFERRED_SCRIPT.findall(template):
        body = re.sub(rb"</script", lambda match: b"<\\/" + match[0][2:], resources[name], flags=re.I)
        scripts.append(b"<script>\n" + body + b"\n</script>")
    page = DEFERRED_SCRIPT.sub(b"", STYLESHEET.sub(style, template))
    return page.replace(b"</body>", b"\n".join(scripts) + b"\n</body>", 1)


JSON_TYPE = "application/json; charset=utf-8"


def json_reply(value, status=200):
    return status, JSON_TYPE, json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def static_response(path, db_path):
    path = path if path != "/" else "/index.html"
    asset = WEB / path.lstrip("/")
    if (asset.suffix.lower() not in PUBLIC_TYPES
            or any(part.startswith(".") or "\\" in part for part in path.split("/") if part)
            or not asset.resolve().is_relative_to(WEB)):
        return json_reply({"error": "자료를 찾을 수 없습니다."}, 404)
    try:
        if asset.parent == WEB and asset.name in BUNDLED_PAGES:
            body = render_page(asset, db_path)
        elif asset == WEB / "discovery-data.js":
            body = current_discovery(db_path)
        else:
            body = asset.read_bytes()
    except OSError:
        return json_reply({"error": "자료를 찾을 수 없습니다."}, 404)
    except (sqlite3.Error, KeyError):
        return json_reply({"error": "현재 공개 자료를 읽지 못했습니다."}, 503)
    mime = guess_type(asset.name)[0] or "application/octet-stream"
    if asset.suffix.lower() in {".html", ".css", ".js", ".svg"}:
        mime += "; charset=utf-8"
    return 200, mime, body


def read_place(db, fields, _enable_ai):
    place = get_place(db, fields.get("kind"), int(fields.get("id", "")))
    return (place, 200) if place else ({"error": "장소를 찾을 수 없습니다."}, 404)


def read_search(db, fields, _enable_ai):
    if not {"q", "kind"} <= fields.keys():
        raise ValueError("검색어와 검색 종류를 입력해 주세요.")
    fields.pop("use_ai", None)
    return search(db, fields), 200


def post_search(db, data, enable_ai):
    if not {"q", "kind", "use_ai"} <= data.keys():
        raise ValueError("검색어, 검색 종류와 AI 사용 여부를 입력해 주세요.")
    if not enable_ai and data["use_ai"] is True:
        raise PermissionError("이 서버에서는 AI 추천을 사용할 수 없습니다.")
    return search(db, data), 200


# Request validation and dispatch use this same set of endpoints.
READ_ENDPOINTS = {
    "health": lambda db, _fields, _ai: ({"status": "ok", "dataset": dataset(db)["source_manifest_sha256"]}, 200),
    "map": lambda db, _fields, _ai: (campus_map(db), 200),
    "restaurants": lambda db, _fields, _ai: ({"places": restaurant_places(db)}, 200),
    "cafeteria": lambda _db, fields, _ai: (today_menu(fields.get("meal", "lunch"),
                                                       fields.get("restaurant", "haeeoreum")), 200),
    "tour": lambda db, _fields, _ai: (tour(db), 200),
    "ai/status": lambda _db, _fields, ai: (ai_status(AI_CONFIG) if ai else {"available": False, "reason": "disabled"}, 200),
    "place": read_place,
    "search": read_search,
}
POST_ENDPOINTS = {"search": post_search, "route": lambda db, data, _ai: (route(db, data), 200)}


def read_api(db, endpoint, query, enable_ai):
    fields = {key: values[0] for key, values in parse_qs(query, max_num_fields=12).items()}
    return READ_ENDPOINTS[endpoint](db, fields, enable_ai)


def post_api(db, endpoint, raw, content_type, enable_ai):
    if not 1 <= len(raw) <= 4096 or content_type.split(";", 1)[0].strip().lower() != "application/json":
        raise ValueError("요청은 4,096바이트 이하의 JSON이어야 합니다.")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("JSON 객체를 입력해 주세요.")
    return POST_ENDPOINTS[endpoint](db, data, enable_ai)


def request_gate(method, path, host, origin, allowed_host, allowed_origin):
    if host != [allowed_host]:
        return json_reply({"error": "요청 주소가 올바르지 않습니다."}, 403)
    if method == "POST" and origin != [allowed_origin]:
        return json_reply({"error": "이 페이지에서 시작한 요청만 처리합니다."}, 403)
    if method not in {"GET", "HEAD", "POST"}:
        return json_reply({"error": "지원하지 않는 요청 방식입니다."}, 405)
    if method == "POST" and not path.startswith("/api/"):
        return json_reply({"error": "자료를 찾을 수 없습니다."}, 404)
    if path.startswith("/api/"):
        endpoint = path.removeprefix("/api/")
        if endpoint not in READ_ENDPOINTS and endpoint not in POST_ENDPOINTS:
            return json_reply({"error": "자료를 찾을 수 없습니다."}, 404)
        allowed = POST_ENDPOINTS if method == "POST" else READ_ENDPOINTS
        if endpoint not in allowed:
            return json_reply({"error": "지원하지 않는 요청 방식입니다."}, 405)
    return None


def visitor_response(db_path, method, path, query, body, content_type, enable_ai):
    if not path.startswith("/api/"):
        return static_response(path, db_path)
    endpoint = path.removeprefix("/api/")
    try:
        with closing(open_database(db_path)) as db:
            db.execute("BEGIN")
            if method == "POST":
                result, status = post_api(db, endpoint, body, content_type, enable_ai)
            else:
                result, status = read_api(db, endpoint, query, enable_ai)
        return json_reply(result, status)
    except PermissionError as error:
        LOGGER.warning("%s %s denied", method, endpoint)
        return json_reply({"error": str(error)}, 403)
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError) as error:
        LOGGER.info("%s %s rejected (%s)", method, endpoint, type(error).__name__)
        return json_reply({"error": str(error)}, 400)
    except sqlite3.Error as error:
        LOGGER.error("%s %s database error (%s)", method, endpoint, type(error).__name__)
        return json_reply({"error": "자료를 읽지 못했습니다."}, 500)


def encode_response(response, accepted):
    status, mime, body = response
    body, headers = response_body(body, ", ".join(accepted))
    return status, headers + [("Content-Type", mime), ("Cache-Control", "no-store, no-transform"),
                              ("X-Content-Type-Options", "nosniff")], body


def visitor_handler(db_path, allowed_host, origin, enable_ai=True, *, internal_http=False):
    class Visitor(SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def setup(self):
            self.connection = self.request
            self.connection.settimeout(10)
            super().setup()

        def handle(self):
            if internal_http and not is_internal_address(self.client_address[0]):
                return
            try:
                super().handle()
            except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
                self.close_connection = True

        def serve_request(self):
            target = urlsplit(self.path)
            path = unquote(target.path)
            gate = request_gate(self.command, path, self.headers.get_all("Host", []),
                                self.headers.get_all("Origin", []), allowed_host, origin)
            raw = b""
            if gate is None and self.command == "POST":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = 0
                if 1 <= length <= 4096:
                    raw = self.rfile.read(length)
            response = gate or visitor_response(db_path, self.command, path, target.query, raw,
                                                self.headers.get("Content-Type", ""), enable_ai)
            status, headers, body = encode_response(response, self.headers.get_all("Accept-Encoding", []))
            self.send_response(status)
            for key, value in headers:
                self.send_header(key, value)
            if status >= 400 and self.command not in {"GET", "HEAD"}:
                self.close_connection = True
                self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = serve_request

    return Visitor


async def backup_each_day(db_path, backup_dir):
    while True:
        try:
            if await asyncio.to_thread(daily_snapshot, db_path, backup_dir):
                LOGGER.info("database backup saved")
        except (OSError, sqlite3.Error, ValueError) as error:
            LOGGER.error("database backup failed (%s)", type(error).__name__)
        await asyncio.sleep(3600)


def visitor_asgi(db_path, host, origin, enable_ai, backup_dir=None, direct_host=None, lan_ai=False, *, proxy_ai=False):
    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            backup = None
            while True:
                event = await receive()
                if event["type"] == "lifespan.startup":
                    if backup_dir:
                        backup = asyncio.create_task(backup_each_day(db_path.resolve(), backup_dir.resolve()))
                    await send({"type": "lifespan.startup.complete"})
                else:
                    if backup:
                        backup.cancel()
                        with suppress(asyncio.CancelledError):
                            await backup
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1003})
            return
        method, path = scope["method"], scope["path"]
        def headers(key):
            return [value.decode("latin-1") for name, value in scope["headers"] if name == key]

        request_host = headers(b"host")
        direct_request = direct_host and request_host == [direct_host]
        if direct_request:
            response = request_gate(method, path, request_host, headers(b"origin"), direct_host, "https://" + direct_host)
        else:
            response = request_gate(method, path, request_host, headers(b"origin"), host, origin)
        body = bytearray()
        if response is None and method == "POST":
            try:
                async with asyncio.timeout(10):
                    while True:
                        event = await receive()
                        if event["type"] == "http.disconnect":
                            return
                        fragment = event.get("body", b"")
                        if len(body) + len(fragment) > 4096:
                            response = json_reply({"error": "요청은 4,096바이트 이하여야 합니다."}, 400)
                            break
                        body.extend(fragment)
                        if not event.get("more_body"):
                            break
            except TimeoutError:
                response = json_reply({"error": "요청을 받는 시간이 초과됐습니다."}, 408)
        if response is None:
            peer = scope.get("client")
            internal_peer = bool(peer and is_internal_address(peer[0]))
            local_ip_host = direct_host is None and request_host == [host]
            internal_ai = lan_ai and (direct_request or local_ip_host) and internal_peer
            proxied_ai = proxy_ai and request_host == [host] and scope.get("scheme") == "https" and internal_peer
            response = await asyncio.to_thread(visitor_response, db_path, method, path,
                                               scope["query_string"].decode("latin-1"), body,
                                               next(iter(headers(b"content-type")), ""), enable_ai or internal_ai or proxied_ai)
        status, fields, payload = await asyncio.to_thread(encode_response, response, headers(b"accept-encoding"))
        await send({"type": "http.response.start", "status": status,
                    "headers": [(key.lower().encode("ascii"), value.encode("latin-1")) for key, value in fields]})
        await send({"type": "http.response.body", "body": b"" if method == "HEAD" else payload})

    return app

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host")
    parser.add_argument("--cert", type=Path)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--db", type=Path, default=DATABASE)
    parser.add_argument("--disable-ai", action="store_true")
    parser.add_argument("--lan-ai", action="store_true", help="내부망에서 직접 HTTPS 포트에 접속할 때 AI 검색 사용")
    parser.add_argument("--proxy-ai", action="store_true", help="공개 도메인의 내부 HTTPS 프록시 요청에 AI 검색 제공")
    parser.add_argument("--lan-http", action="store_true", help="내부 IPv4 주소에서 방문자 HTTP를 제공")
    parser.add_argument("--asgi", action="store_true", help="Hypercorn에서 인증서로 직접 HTTPS를 제공")
    parser.add_argument("--backup-dir", type=Path, help="직접 HTTPS 서버가 날짜별 백업을 저장할 폴더")
    settings = parser.parse_args()
    if settings.backup_dir and not settings.asgi:
        parser.error("정기 백업은 --asgi와 함께 사용해 주세요.")
    use_tls = bool(settings.cert and settings.key)
    if settings.lan_http:
        try:
            interface = IPv4Address(settings.bind)
        except ValueError:
            parser.error("내부 HTTP는 내부 IPv4 주소를 --bind로 지정해야 합니다.")
        if use_tls or not any(interface in network for network in INTERNAL_NETWORKS):
            parser.error("내부 HTTP는 내부 IPv4 주소에만 사용할 수 있습니다.")
    if bool(settings.cert) != bool(settings.key) or (settings.bind not in {"127.0.0.1", "localhost"} and not (use_tls or settings.lan_http)):
        parser.error("외부 요청을 받으려면 인증서와 개인 키가 필요합니다.")
    host = settings.host or f"{settings.bind}:{settings.port}"
    origin = ("https://" if use_tls else "http://") + host
    local_ai = settings.bind in {"127.0.0.1","localhost"} and urlsplit(origin).hostname in {"127.0.0.1","localhost"}
    direct_host = f"{host}:{settings.port}" if ":" not in host and settings.port != 443 else None
    if settings.lan_ai and (not settings.asgi or not use_tls or (not direct_host and host != f"{settings.bind}:{settings.port}") or settings.disable_ai
                            or not is_internal_address(settings.bind)):
        parser.error("내부 AI는 내부 주소의 직접 HTTPS와 전용 포트에서만 사용합니다.")
    if settings.proxy_ai and (not settings.asgi or not use_tls or not direct_host or settings.disable_ai
                              or not is_internal_address(settings.bind)):
        parser.error("프록시 AI는 공개 호스트 이름을 지정한 내부 ASGI HTTPS 원본에서 사용합니다.")
    if settings.asgi:
        if not use_tls:
            parser.error("Hypercorn의 직접 HTTPS에는 인증서와 개인 키가 필요합니다.")
        try:
            from hypercorn.asyncio import serve
            from hypercorn.config import Config
        except ImportError:
            parser.error("Hypercorn을 설치해 주세요. python -m pip install -r SKKU_MAP/requirements.txt")
        config = Config()
        config.bind = [f"{settings.bind}:{settings.port}"]
        config.certfile, config.keyfile = str(settings.cert), str(settings.key)
        config.backlog = 128
        config.read_timeout = 20
        config.ssl_handshake_timeout = 10
        config.keep_alive_timeout = 15
        config.errorlog = "-"
        app = visitor_asgi(settings.db, host, origin, local_ai and not settings.disable_ai, settings.backup_dir,
                           direct_host, settings.lan_ai, proxy_ai=settings.proxy_ai)
        asyncio.run(serve(app, config, mode="asgi"))
        return
    server = VisitorHTTPServer((settings.bind, settings.port),
        visitor_handler(settings.db, host, origin, local_ai and not settings.disable_ai, internal_http=settings.lan_http))
    if use_tls:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(settings.cert, settings.key)
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    with server:
        print(origin, flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
