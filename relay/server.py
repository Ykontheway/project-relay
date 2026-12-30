"""Zero-dependency local HTTP demo for Project Relay M3."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlparse

from .api import command_response, dispatch
from .coordination import actor_workbench, project_dashboard
from .demo import build_demo_workspace
from .governance import GovernanceError, NotFound, PermissionDenied, ProjectWorkspace, VersionConflict


INDEX_FILE = Path(__file__).parent / 'web' / 'index.html'


def error_status(exc):
    if isinstance(exc, PermissionDenied):
        return 403
    if isinstance(exc, NotFound):
        return 404
    if isinstance(exc, VersionConflict):
        return 409
    if isinstance(exc, GovernanceError):
        return 400
    return 500


def create_server(data_path=None, *, host='127.0.0.1', port=8765, demo=False):
    data_path = Path(data_path) if data_path else None
    if data_path and data_path.exists():
        workspace = ProjectWorkspace.load(data_path)
    elif demo:
        workspace = build_demo_workspace()
        if data_path:
            workspace.save(data_path)
    else:
        workspace = ProjectWorkspace()

    lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        server_version = 'ProjectRelayM3/0.1'

        def log_message(self, fmt, *args):
            # Keep test output clean; errors are returned as JSON.
            return

        def _send_json(self, status, payload):
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def _query(self):
            return {k: values[-1] for k, values in parse_qs(urlparse(self.path).query).items()}

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path in {'/', '/index.html'}:
                body = INDEX_FILE.read_bytes()
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if parsed.path == '/api/workbench':
                query = self._query()
                actor = query.get('actor', 'alice')
                with lock:
                    try:
                        self._send_json(200, {'ok': True, 'workbench': actor_workbench(workspace, actor)})
                    except GovernanceError as exc:
                        self._send_json(error_status(exc), {'ok': False, 'error': str(exc)})
                return

            if parsed.path == '/api/dashboard':
                query = self._query()
                actor = query.get('actor', 'alice')
                project_id = query.get('project')
                if not project_id:
                    self._send_json(400, {'ok': False, 'error': 'project is required'})
                    return
                with lock:
                    try:
                        dashboard = project_dashboard(workspace, actor, project_id)
                        self._send_json(200, {'ok': True, 'dashboard': dashboard})
                    except GovernanceError as exc:
                        self._send_json(error_status(exc), {'ok': False, 'error': str(exc)})
                return

            self._send_json(404, {'ok': False, 'error': 'not found'})

        def do_POST(self):
            if urlparse(self.path).path != '/api/commands':
                self._send_json(404, {'ok': False, 'error': 'not found'})
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                raw = self.rfile.read(length) if length else b'{}'
                request = json.loads(raw.decode('utf-8'))
                actor = request.get('actor', 'alice')
                command = request.get('command')
                payload = request.get('payload') or {}
                with lock:
                    result = dispatch(workspace, actor, command, payload)
                    if data_path:
                        workspace.save(data_path)
                    response = command_response(workspace, actor, result)
                self._send_json(200, response)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                self._send_json(400, {'ok': False, 'error': f'invalid JSON: {exc}'})
            except GovernanceError as exc:
                self._send_json(error_status(exc), {'ok': False, 'error': str(exc)})
            except KeyError as exc:
                self._send_json(400, {'ok': False, 'error': f'missing field: {exc}'})

    return ThreadingHTTPServer((host, port), Handler)


def run(data_path=None, *, host='127.0.0.1', port=8765, demo=False):
    server = create_server(data_path, host=host, port=port, demo=demo)
    print(f'Project Relay M3 running at http://{host}:{server.server_address[1]}')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
