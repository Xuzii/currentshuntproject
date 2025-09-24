# Phone Connectivity Setup

## Quick Start

1. **Start phone connectivity on your Pico W:**
   ```
   > phone
   ```

2. **On your phone:**
   - Connect to WiFi network: `CurrentTester`
   - Password: `tester123`
   - Browse to: `http://192.168.4.1`

3. **Done!** You can now monitor and control your current tester from your phone.

## Features

### Mobile Web Interface
- **Real-time monitoring**: Current readings update every 2 seconds
- **Manual control**: Set duty cycle directly from your phone
- **Quick tests**: Run automotive profiles with one tap
- **Emergency stop**: Instant safety shutdown
- **Data export**: Download measurement data as CSV

### Available Commands
- **Set Current**: Enter 0-100% duty cycle
- **Emergency Stop**: Immediate shutdown
- **Read Current**: Take single measurement
- **Quick Profiles**: Engine start, city driving, highway, accessories
- **Test Controls**: Sine wave and step tests
- **Data Management**: Export, clear, and logging controls

## Troubleshooting

### Can't connect to WiFi
- Make sure the access point is started: type `phone` on Pico W
- Check network name: `CurrentTester`
- Verify password: `tester123`
- Try forgetting and reconnecting to the network

### Web page won't load
- Ensure you're connected to the `CurrentTester` network
- Try these URLs:
  - `http://192.168.4.1`
  - `http://192.168.4.1/`
- Check network status on Pico W: type `network`

### Commands not working
- Check if web server is running: type `network` on Pico W
- Try refreshing the web page
- Emergency stop always works: use the red button

## Advanced Usage

### Custom WiFi Settings
Edit the settings in `main.py`:
```python
AP_SSID = "YourNetworkName"
AP_PASSWORD = "yourpassword"  # Min 8 characters
```

### Commands from Pico W Console
```
phone     - Start WiFi AP and web server
network   - Show connection status
stopweb   - Stop web server only
stopap    - Stop access point only
```

### Memory Management
The system automatically manages memory:
- Keeps last 200 data points
- Auto-trims older data
- Force cleanup: type `memory` on console

## Technical Details

- **WiFi Mode**: Access Point (AP)
- **Default IP**: 192.168.4.1
- **Web Server Port**: 80
- **Update Rate**: 2 seconds
- **Max Connections**: 5 simultaneous
- **Data Format**: JSON API + HTML interface

## Safety Notes

- Emergency stop always available (red button)
- Tests run in background threads
- Web interface doesn't override safety limits
- Physical console always has full control