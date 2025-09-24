import socket
import json
import gc
import utime
import _thread
from machine import Pin

class WebServer:
    def __init__(self, tester_instance, port=80):
        self.tester = tester_instance
        self.port = port
        self.socket = None
        self.running = False
        self.clients = []

    def start(self):
        """Start the web server"""
        try:
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.socket.bind(('0.0.0.0', self.port))
            self.socket.listen(5)
            self.running = True
            print(f"Web server started on port {self.port}")

            # Start handling connections in a separate thread
            _thread.start_new_thread(self._handle_connections, ())

        except Exception as e:
            print(f"Failed to start web server: {e}")
            return False
        return True

    def stop(self):
        """Stop the web server"""
        self.running = False
        if self.socket:
            self.socket.close()
        print("Web server stopped")

    def _handle_connections(self):
        """Handle incoming connections"""
        while self.running:
            try:
                self.socket.settimeout(1.0)  # Add timeout
                conn, addr = self.socket.accept()
                print(f"Connection from {addr}")
                self._handle_client(conn)
            except OSError as e:
                if self.running and e.args[0] != 110:  # Not timeout
                    print(f"Connection error: {e}")
                    utime.sleep(0.5)  # Longer delay on error
            except Exception as e:
                if self.running:
                    print(f"Unexpected error: {e}")
                    utime.sleep(0.5)

    def _handle_client(self, conn):
        """Handle individual client requests"""
        try:
            conn.settimeout(2.0)  # Set client timeout
            request = conn.recv(1024).decode('utf-8')
            if not request:
                return

            lines = request.split('\n')
            method_line = lines[0]

            if 'GET /' in method_line and 'HTTP' in method_line:
                path = method_line.split()[1]
                self._route_request(conn, path)

        except OSError as e:
            print(f"Client timeout/error: {e}")
        except Exception as e:
            print(f"Client handling error: {e}")
        finally:
            try:
                conn.settimeout(None)
                conn.close()
            except:
                pass
            # Small delay to prevent overwhelming WiFi chip
            utime.sleep_ms(50)

    def _route_request(self, conn, path):
        """Route requests to appropriate handlers"""
        if path == '/' or path == '/index.html':
            self._serve_dashboard(conn)
        elif path == '/api/status':
            self._api_status(conn)
        elif path == '/api/data':
            self._api_data(conn)
        elif path.startswith('/api/command/'):
            command = path.replace('/api/command/', '')
            self._api_command(conn, command)
        else:
            self._serve_404(conn)

    def _serve_dashboard(self, conn):
        """Serve the main dashboard HTML - lightweight version"""
        html = """<!DOCTYPE html>
<html>
<head>
<title>Tester</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{font-family:Arial;margin:10px;background:#f5f5f5}
.card{background:white;margin:10px 0;padding:15px;border-radius:5px}
.row{display:flex;gap:10px;margin:5px 0}
.metric{flex:1;text-align:center;padding:10px;background:#e3f2fd;border-radius:3px}
button{padding:10px;border:none;border-radius:3px;cursor:pointer;flex:1}
.blue{background:#2196F3;color:white}
.green{background:#4CAF50;color:white}
.orange{background:#FF9800;color:white}
.red{background:#f44336;color:white}
input{width:100%;padding:8px;margin:5px 0;border:1px solid #ddd;border-radius:3px}
#current{font-size:20px;font-weight:bold;color:#2196F3}
</style>
</head>
<body>
<h2>Current Tester</h2>

<div class="card">
<h3>Status</h3>
<div class="row">
<div class="metric">Current<br><span id="current">0.00 mA</span></div>
<div class="metric">Duty<br><span id="duty">0%</span></div>
</div>
<div class="row">
<div class="metric">Test<br><span id="status">Idle</span></div>
<div class="metric">Memory<br><span id="mem">0 KB</span></div>
</div>
</div>

<div class="card">
<h3>Control</h3>
<input type="number" id="duty-input" placeholder="Duty 0-100%" min="0" max="100">
<div class="row">
<button class="blue" onclick="setDuty()">Set</button>
<button class="red" onclick="emergency()">STOP</button>
</div>
<div class="row">
<button class="green" onclick="read()">Read</button>
<button onclick="refresh()">Refresh</button>
</div>
</div>

<div class="card">
<h3>Tests</h3>
<div class="row">
<button class="blue" onclick="profile('engine_start')">Engine</button>
<button class="blue" onclick="profile('city_driving')">City</button>
</div>
<div class="row">
<button class="blue" onclick="profile('accessory_test')">Access</button>
<button class="orange" onclick="sine()">Sine</button>
</div>
</div>

<script>
function cmd(c){fetch('/api/command/'+c).then(r=>r.json()).then(d=>refresh())}
function api(e,cb){fetch('/api/'+e).then(r=>r.json()).then(cb)}

function refresh(){
api('status',function(d){
document.getElementById('current').textContent=d.current.toFixed(2)+' mA'
document.getElementById('duty').textContent=d.duty.toFixed(1)+'%'
document.getElementById('status').textContent=d.test_running?'Testing':'Idle'
document.getElementById('mem').textContent=Math.round(d.memory/1024)+' KB'
})
}

function setDuty(){
var d=document.getElementById('duty-input').value
if(d>=0&&d<=100)cmd('set_'+d)
else alert('Enter 0-100')
}

function emergency(){cmd('set_0')}
function read(){cmd('read')}
function profile(p){if(confirm('Run '+p+'?'))cmd('profile_'+p)}
function sine(){if(confirm('Sine test?'))cmd('sine_30_0.1_100')}

refresh()
setInterval(refresh,5000)
</script>
</body>
</html>"""

        self._send_response(conn, html, 'text/html')

    def _api_status(self, conn):
        """API endpoint for current status"""
        try:
            measurement = self.tester.read_current(1)  # Quick single sample
            status = {
                'current': measurement['current_ma'],
                'duty': self.tester.current_duty_cycle,
                'expected': self.tester.get_expected_current_ma(),
                'test_running': globals().get('test_running', False),
                'logging': globals().get('logging_active', False),
                'memory': gc.mem_free(),
                'data_points': len(globals().get('measurement_data', []))
            }
            self._send_json(conn, status)
        except Exception as e:
            self._send_json(conn, {'error': str(e)}, 500)

    def _api_data(self, conn):
        """API endpoint for measurement data"""
        try:
            data = globals().get('measurement_data', [])
            # Send last 50 points to avoid memory issues
            recent_data = data[-50:] if len(data) > 50 else data
            self._send_json(conn, {'data': recent_data, 'total': len(data)})
        except Exception as e:
            self._send_json(conn, {'error': str(e)}, 500)

    def _api_command(self, conn, command):
        """API endpoint for executing commands"""
        try:
            result = {'status': 'ok', 'command': command}

            if command.startswith('set_'):
                duty = float(command.replace('set_', ''))
                self.tester.set_current_percent(duty)
                result['message'] = f'Current set to {duty}%'

            elif command == 'read':
                measurement = self.tester.read_current()
                result['measurement'] = measurement

            elif command == 'emergency':
                self.tester.set_current_percent(0)
                globals()['test_running'] = False
                result['message'] = 'Emergency stop activated'

            elif command.startswith('profile_'):
                profile = command.replace('profile_', '')
                _thread.start_new_thread(self.tester.run_custom_profile, (profile,))
                result['message'] = f'Started profile: {profile}'

            elif command.startswith('sine_'):
                parts = command.split('_')
                if len(parts) >= 4:
                    duration = int(parts[1])
                    freq = float(parts[2])
                    amp = float(parts[3])
                    _thread.start_new_thread(self.tester.run_sine_wave, (duration, freq, amp))
                    result['message'] = f'Started sine wave test'

            elif command.startswith('step_'):
                duration = int(command.replace('step_', ''))
                _thread.start_new_thread(self.tester.run_step_test, (duration,))
                result['message'] = f'Started step test'

            elif command == 'log_start':
                globals()['logging_active'] = True
                result['message'] = 'Logging started'

            elif command == 'log_stop':
                globals()['logging_active'] = False
                result['message'] = 'Logging stopped'

            elif command == 'clear':
                globals()['measurement_data'] = []
                gc.collect()
                result['message'] = 'Data cleared'

            else:
                result = {'status': 'error', 'message': 'Unknown command'}

            self._send_json(conn, result)

        except Exception as e:
            self._send_json(conn, {'status': 'error', 'message': str(e)}, 500)

    def _send_response(self, conn, content, content_type='text/html', status=200):
        """Send HTTP response"""
        try:
            response = f"""HTTP/1.1 {status} OK\r
Content-Type: {content_type}\r
Content-Length: {len(content)}\r
Connection: close\r
Access-Control-Allow-Origin: *\r
\r
{content}"""
            conn.send(response.encode('utf-8'))
        except Exception as e:
            print(f"Response send error: {e}")

    def _send_json(self, conn, data, status=200):
        """Send JSON response"""
        json_str = json.dumps(data)
        self._send_response(conn, json_str, 'application/json', status)

    def _serve_404(self, conn):
        """Serve 404 error"""
        html = "<h1>404 Not Found</h1><p>The requested resource was not found.</p>"
        self._send_response(conn, html, 'text/html', 404)