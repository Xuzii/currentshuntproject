import socket
import json
import gc
import utime

class SimpleWebServer:
    def __init__(self, tester_instance):
        self.tester = tester_instance
        self.socket = None
        self.running = False

    def start(self):
        """Start minimal web server"""
        try:
            self.socket = socket.socket()
            self.socket.bind(('0.0.0.0', 80))
            self.socket.listen(1)  # Only 1 connection at a time
            self.running = True
            print("Simple web server started")
            return True
        except Exception as e:
            print(f"Server start failed: {e}")
            return False

    def stop(self):
        """Stop web server"""
        self.running = False
        if self.socket:
            try:
                self.socket.close()
            except:
                pass
        print("Web server stopped")

    def handle_one_request(self):
        """Handle single request - call this in main loop"""
        if not self.running:
            return False

        try:
            self.socket.settimeout(0.01)  # Much shorter timeout for non-blocking
            conn, addr = self.socket.accept()
            # print(f"Connection from {addr}")  # Reduced debug spam

            try:
                conn.settimeout(5.0)  # Longer timeout for actual request
                request = conn.recv(1024)  # Larger buffer

                if not request:
                    conn.close()
                    return True

                try:
                    request_str = request.decode('utf-8')
                except UnicodeDecodeError:
                    request_str = str(request)
                # Removed debug output to reduce spam
                # print(f"Request: {request_str.split()[0:3] if request_str.split() else 'Invalid'}")  # Debug

                if 'GET /' in request_str:
                    if '/api/status' in request_str:
                        self._send_status(conn)
                    elif '/api/data' in request_str:
                        self._send_data(conn)
                    elif '/api/command/' in request_str:
                        cmd = request_str.split('/api/command/')[1].split(' ')[0]
                        self._handle_command(conn, cmd)
                    else:
                        self._send_page(conn)
                else:
                    # Send 404 for other requests
                    conn.send(b"HTTP/1.0 404 Not Found\r\n\r\n404 Not Found")

                conn.close()

            except Exception as e:
                print(f"Request processing error: {e}")
                try:
                    conn.close()
                except:
                    pass

        except OSError:
            pass  # Timeout or no connection - normal for non-blocking
        except Exception as e:
            print(f"Connection error: {e}")

        return True

    def _send_status(self, conn):
        """Send current status as JSON"""
        try:
            m = self.tester.read_current(1)
            data = {
                'current': round(m['current_ma'], 2),
                'duty': round(self.tester.current_duty_cycle, 1),
                'test_running': globals().get('test_running', False),
                'memory': gc.mem_free()
            }

            response = f"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n{json.dumps(data)}"
            conn.send(response.encode())
        except Exception as e:
            conn.send(b"HTTP/1.0 500 Error\r\n\r\n")

    def _send_data(self, conn):
        """Send lightweight data for graphing"""
        try:
            m = self.tester.read_current(1)
            expected = self.tester.get_expected_current_ma()

            data = {
                'current': round(m['current_ma'], 2),
                'expected': round(expected, 2),
                'duty': round(self.tester.current_duty_cycle, 1),
                'test_running': globals().get('test_running', False)
            }

            response = f"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n{json.dumps(data)}"
            conn.send(response.encode())
        except Exception as e:
            conn.send(b"HTTP/1.0 500 Error\r\n\r\n")

    def _handle_command(self, conn, command):
        """Handle API commands"""
        try:
            if command.startswith('set_'):
                duty = float(command[4:])
                self.tester.set_current_percent(duty)
                result = {'status': 'ok', 'duty': duty}
            elif command == 'read':
                m = self.tester.read_current(1)
                result = {'current': m['current_ma']}
            elif command == 'emergency':
                self.tester.set_current_percent(0)
                result = {'status': 'emergency_stop'}
            else:
                result = {'error': 'unknown_command'}

            response = f"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n{json.dumps(result)}"
            conn.send(response.encode())
        except Exception as e:
            conn.send(b"HTTP/1.0 500 Error\r\n\r\n")

    def _send_page(self, conn):
        """Send lightweight graph-only page"""
        html = """<!DOCTYPE html>
<html><head><title>Current Monitor</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{font-family:Arial;margin:10px;background:#000;color:#0f0}
#status{font-size:14px;margin:5px 0;color:#0f0}
#chart{width:100%;height:400px;background:#001;border:1px solid #0f0}
.info{font-size:12px;color:#888;margin:2px 0}
</style></head>
<body>
<h3>Current Monitor</h3>
<div id="status">Loading...</div>
<canvas id="chart" width="800" height="400"></canvas>
<div class="info">Green: Measured | Blue: Expected | Use CLI for control</div>
<script>
let chart = document.getElementById('chart');
let ctx = chart.getContext('2d');
let data = [];
let startTime = Date.now();
let maxPoints = 100;

function drawChart() {
  ctx.fillStyle = '#001';
  ctx.fillRect(0, 0, chart.width, chart.height);

  if (data.length < 2) return;

  let maxCurrent = Math.max(...data.map(d => Math.max(d.measured, d.expected)), 50);
  let timespan = Math.max(data[data.length-1].time - data[0].time, 30);

  // Draw grid
  ctx.strokeStyle = '#222';
  ctx.lineWidth = 1;
  for (let i = 0; i <= 10; i++) {
    let y = i * chart.height / 10;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(chart.width, y);
    ctx.stroke();
  }

  // Draw measured current (green)
  ctx.strokeStyle = '#0f0';
  ctx.lineWidth = 2;
  ctx.beginPath();
  data.forEach((point, i) => {
    let x = (point.time - data[0].time) / timespan * chart.width;
    let y = chart.height - (point.measured / maxCurrent * chart.height);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();

  // Draw expected current (blue)
  ctx.strokeStyle = '#00f';
  ctx.lineWidth = 1;
  ctx.beginPath();
  data.forEach((point, i) => {
    let x = (point.time - data[0].time) / timespan * chart.width;
    let y = chart.height - (point.expected / maxCurrent * chart.height);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();

  // Draw scale
  ctx.fillStyle = '#0f0';
  ctx.font = '10px Arial';
  ctx.fillText(maxCurrent.toFixed(1) + ' mA', 5, 15);
  ctx.fillText('0 mA', 5, chart.height - 5);
}

function updateData() {
  fetch('/api/data').then(r => r.json()).then(response => {
    let now = (Date.now() - startTime) / 1000;
    data.push({
      time: now,
      measured: response.current || 0,
      expected: response.expected || 0
    });

    if (data.length > maxPoints) {
      data = data.slice(-maxPoints);
    }

    drawChart();

    document.getElementById('status').innerHTML =
      'Current: ' + (response.current || 0).toFixed(2) + ' mA | ' +
      'Duty: ' + (response.duty || 0).toFixed(1) + '% | ' +
      'Status: ' + (response.test_running ? 'Testing' : 'Idle');
  }).catch(e => console.log(e));
}

updateData();
setInterval(updateData, 2000);  // Reduced from 500ms to 2s to reduce spam
</script></body></html>"""

        response = f"HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n{html}"
        conn.send(response.encode())