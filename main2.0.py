import machine
import utime
import math
import json
import gc
import network
import sys
import io
from machine import Pin, ADC, PWM
from simple_web import SimpleWebServer
from wifi_recovery import wifi_recovery, restart_system

# Hardware setup
relay_pin = Pin(15, Pin.OUT)
pwm_relay = PWM(relay_pin)
pwm_relay.freq(1000)  # 1kHz PWM frequency
adc = ADC(0)
led = Pin(25, Pin.OUT)

# Constants
SENSE_RESISTOR = 10.0
MAX_CURRENT_MA = 45.5  # Maximum current at 100% duty cycle

# Data storage with memory management
measurement_data = []
logging_active = False
test_running = False
MAX_DATA_POINTS = 200  # Reduced from 1000 to prevent memory issues

# Web server instance
web_server = None

# WiFi Access Point configuration
AP_SSID = "CurrentTester"
AP_PASSWORD = "tester123"  # At least 8 characters

class NonBlockingInput:
    def __init__(self):
        self.input_buffer = ""
        self.prompt_shown = False

    def poll_input(self):
        """Check for available input without blocking"""
        try:
            # Try different methods to check for input availability
            if hasattr(sys.stdin, 'any') and sys.stdin.any():
                char = sys.stdin.read(1)
            elif hasattr(sys.stdin, 'buffer') and hasattr(sys.stdin.buffer, 'in_waiting') and sys.stdin.buffer.in_waiting > 0:
                char = sys.stdin.read(1)
            else:
                # Try a very short timeout read
                import select
                if select.select([sys.stdin], [], [], 0)[0]:
                    char = sys.stdin.read(1)
                else:
                    return None
        except:
            # Fallback for systems without select - try direct read with timeout
            try:
                # This might block on some systems
                old_timeout = getattr(sys.stdin, 'timeout', None)
                if hasattr(sys.stdin, 'settimeout'):
                    sys.stdin.settimeout(0.001)  # 1ms timeout
                char = sys.stdin.read(1)
                if old_timeout is not None and hasattr(sys.stdin, 'settimeout'):
                    sys.stdin.settimeout(old_timeout)
                if not char:
                    return None
            except:
                return None

        try:
            if char == '\n' or char == '\r':
                if self.input_buffer.strip():
                    result = self.input_buffer.strip()
                    self.input_buffer = ""
                    self.prompt_shown = False
                    print()  # New line after command
                    return result
                else:
                    self.show_prompt()
                    return None
            elif char == '\x08' or char == '\x7f':  # Backspace
                if self.input_buffer:
                    self.input_buffer = self.input_buffer[:-1]
                    print("\b \b", end="")
                return None
            elif char and ord(char) >= 32:  # Printable characters
                self.input_buffer += char
                print(char, end="")
                return None
        except:
            return None

        return None

    def show_prompt(self):
        """Show prompt if not already shown"""
        if not self.prompt_shown:
            print("> ", end="")
            self.prompt_shown = True

class VariableCurrentTester:
    def __init__(self):
        self.current_duty_cycle = 0  # 0-100%
        self.start_time = utime.time()
        self.pwm_frequency = 1000  # 1kHz
        
    def set_current_percent(self, percent):
        """Set current as percentage (0-100%) using PWM"""
        try:
            if percent < 0:
                percent = 0
            elif percent > 100:
                percent = 100

            self.current_duty_cycle = percent

            # Convert percent to PWM duty cycle (0-65535)
            duty_value = int((percent / 100.0) * 65535)

            # Disable WiFi interrupts temporarily to prevent bus conflicts
            machine.disable_irq()

            try:
                # Add retry logic for PWM operations to handle bus errors
                success = False
                for attempt in range(5):  # Increased retries
                    try:
                        pwm_relay.duty_u16(duty_value)
                        success = True
                        break
                    except OSError as e:
                        if "CYW43" in str(e) or "Bus error" in str(e):
                            # WiFi bus error - wait longer and retry
                            utime.sleep_ms(20 + attempt * 10)  # Progressive delay
                            continue
                        else:
                            print(f"PWM error: {e}")
                            break

                if not success:
                    print(f"Failed to set PWM after 5 attempts")
                    return False

                # LED brightness follows current level
                led_duty = int((percent / 100.0) * 65535)
                if not hasattr(self, 'led_pwm'):
                    try:
                        self.led_pwm = PWM(led)
                        self.led_pwm.freq(1000)
                    except OSError as e:
                        print(f"LED PWM init error: {e}")
                        # Don't return False here - relay PWM is more important

                # Retry LED PWM as well
                if hasattr(self, 'led_pwm'):
                    for attempt in range(3):
                        try:
                            self.led_pwm.duty_u16(led_duty)
                            break
                        except OSError:
                            if attempt < 2:
                                utime.sleep_ms(10)

            finally:
                # Re-enable interrupts
                machine.enable_irq()

            utime.sleep_ms(10)  # Reduced settling time
            return True

        except Exception as e:
            machine.enable_irq()  # Ensure interrupts are re-enabled
            print(f"Set current error: {e}")
            return False
    
    def get_expected_current_ma(self):
        """Calculate expected current based on duty cycle"""
        return (self.current_duty_cycle / 100.0) * MAX_CURRENT_MA
    
    def read_current(self, samples=10):
        """Read current with averaging for accuracy"""
        readings = []
        for _ in range(samples):
            raw = adc.read_u16()
            readings.append(raw)
            utime.sleep_ms(1)
        
        avg_raw = sum(readings) / len(readings)
        voltage = (avg_raw / 65535.0) * 3.3
        current = voltage / SENSE_RESISTOR
        
        return {
            'current_ma': current * 1000,
            'voltage_mv': voltage * 1000,
            'adc_raw': int(avg_raw),
            'timestamp': utime.time() - self.start_time,
            'duty_cycle': self.current_duty_cycle
        }
    
    def log_measurement(self, measurement, external_shunt_reading=None):
        """Add measurement to data log with memory management"""
        global measurement_data, logging_active, MAX_DATA_POINTS
        
        if not logging_active:
            return
            
        expected_ma = self.get_expected_current_ma()
        error_percent = 0
        if expected_ma > 0:
            error_percent = ((measurement['current_ma'] - expected_ma) / expected_ma) * 100
            
        # Create compact data point (use shorter keys to save memory)
        data_point = {
            't': round(measurement['timestamp'], 2),  # time
            'd': round(measurement['duty_cycle'], 1),  # duty
            'm': round(measurement['current_ma'], 3),  # measured
            'e': round(expected_ma, 3),               # expected
            'err': round(error_percent, 2)            # error
        }
        
        measurement_data.append(data_point)
        
        # More aggressive memory management
        if len(measurement_data) > MAX_DATA_POINTS:
            # Keep only the most recent half of the data
            measurement_data = measurement_data[-MAX_DATA_POINTS//2:]
            gc.collect()  # Force garbage collection
            print(f"[Memory] Trimmed data to {len(measurement_data)} points")
    
    def run_sine_wave(self, duration_seconds=30, frequency_hz=0.1, amplitude_percent=100):
        """Generate sine wave current pattern"""
        global test_running, logging_active
        
        print(f"=== Sine Wave Test ===")
        print(f"Duration: {duration_seconds}s, Frequency: {frequency_hz}Hz, Amplitude: {amplitude_percent}%")
        print("Time(s),Duty%,Current(mA),Expected(mA),Error(%)")
        
        test_running = True
        logging_active = True
        
        test_start = utime.time()
        sample_rate = 5  # 5Hz sampling
        
        try:
            sample_count = 0
            while True:
                current_time = utime.time() - test_start
                
                if current_time >= duration_seconds:
                    break
                
                # Calculate sine wave value (0 to amplitude_percent)
                sine_value = math.sin(2 * math.pi * frequency_hz * current_time)
                duty_percent = ((sine_value + 1) / 2) * amplitude_percent
                
                # Set current level
                self.set_current_percent(duty_percent)
                
                # Measure
                measurement = self.read_current(3)
                self.log_measurement(measurement)
                
                # Display every few samples to avoid overwhelming output
                if sample_count % 2 == 0:
                    expected = self.get_expected_current_ma()
                    error = ((measurement['current_ma'] - expected) / expected * 100) if expected > 0 else 0
                    print(f"{current_time:6.1f},{duty_percent:6.1f},{measurement['current_ma']:8.2f},{expected:11.2f},{error:8.2f}")
                
                sample_count += 1
                utime.sleep(0.2)  # 5Hz sampling
                
        except MemoryError:
            print("Memory error - stopping test")
        
        self.set_current_percent(0)  # Turn off
        test_running = False
        
        print("\n=== Sine Wave Complete ===")
        print(f"Logged {len(measurement_data)} data points")
        gc.collect()
        self.print_statistics()
    
    def run_step_test(self, duration_seconds=60):
        """PWM-based step test with multiple current levels"""
        global test_running, logging_active
        
        print(f"=== PWM Step Test ===")
        print(f"Duration: {duration_seconds} seconds")
        print("Time(s),Duty%,Current(mA),Expected(mA),Error(%)")
        
        test_running = True
        logging_active = True
        
        # Step sequence
        step_duration = duration_seconds // 7
        sequence = [
            (0, 0, "Off"),
            (step_duration, 25, "25% Power"),
            (step_duration * 2, 50, "50% Power"),
            (step_duration * 3, 75, "75% Power"), 
            (step_duration * 4, 100, "100% Power"),
            (step_duration * 5, 50, "50% Power"),
            (step_duration * 6, 25, "25% Power"),
            (duration_seconds, 0, "Test Complete")
        ]
        
        test_start = utime.time()
        step_index = 0
        self.set_current_percent(0)
        
        try:
            while step_index < len(sequence) - 1:
                current_time = utime.time() - test_start
                
                # Check for next step
                if current_time >= sequence[step_index + 1][0]:
                    step_index += 1
                    new_duty = sequence[step_index][1]
                    description = sequence[step_index][2]
                    
                    print(f"\n--- {description} at {current_time:.1f}s ---")
                    self.set_current_percent(new_duty)
                
                # Measure and log
                measurement = self.read_current()
                self.log_measurement(measurement)
                
                # Display
                expected = self.get_expected_current_ma()
                error = ((measurement['current_ma'] - expected) / expected * 100) if expected > 0 else 0
                
                print(f"{current_time:6.1f},{self.current_duty_cycle:6.1f},{measurement['current_ma']:8.2f},{expected:11.2f},{error:8.2f}")
                
                utime.sleep(0.5)
                
                if current_time >= duration_seconds:
                    break
                    
        except MemoryError:
            print("Memory error - stopping test")
        
        self.set_current_percent(0)
        test_running = False
        
        print("\n=== Step Test Complete ===")
        self.print_statistics()
    
    def run_ramp_test(self, duration_seconds=60, start_percent=0, end_percent=100):
        """Linear ramp from start to end percentage"""
        global test_running, logging_active
        
        print(f"=== Ramp Test: {start_percent}% to {end_percent}% ===")
        print("Time(s),Duty%,Current(mA),Expected(mA),Error(%)")
        
        test_running = True
        logging_active = True
        
        test_start = utime.time()
        
        try:
            while True:
                current_time = utime.time() - test_start
                
                if current_time >= duration_seconds:
                    break
                
                # Calculate current duty cycle for linear ramp
                progress = current_time / duration_seconds
                duty_percent = start_percent + (end_percent - start_percent) * progress
                
                self.set_current_percent(duty_percent)
                
                # Measure
                measurement = self.read_current(5)
                self.log_measurement(measurement)
                
                # Display
                expected = self.get_expected_current_ma()
                error = ((measurement['current_ma'] - expected) / expected * 100) if expected > 0 else 0
                
                print(f"{current_time:6.1f},{duty_percent:6.1f},{measurement['current_ma']:8.2f},{expected:11.2f},{error:8.2f}")
                
                utime.sleep(0.2)
                
        except MemoryError:
            print("Memory error - stopping test")
        
        self.set_current_percent(0)
        test_running = False
        
        print("\n=== Ramp Test Complete ===")
        self.print_statistics()
    
    def run_custom_profile(self, profile_name):
        """Run predefined test profiles using PWM - Enhanced with realistic automotive scenarios"""
        global test_running, logging_active
        
        # Define comprehensive automotive profiles with (time, duty_percent, description)
        profiles = {
            'engine_start': [
                (0, 0, "Key Off - No Load"),
                (2, 15, "Accessory Mode - Radio/Clock"),
                (4, 30, "Ignition On - Fuel Pump Prime"),
                (6, 100, "Starter Engage - Peak Draw"),
                (8, 85, "Cranking - High Draw"),
                (10, 40, "Engine Catch - Ignition System"),
                (12, 25, "Engine Running - Base Load"),
                (15, 20, "Idle Stabilized"),
                (20, 0, "Key Off")
            ],
            
            'cold_start_winter': [
                (0, 0, "Frozen Engine - Key Off"),
                (3, 20, "Glow Plugs/Block Heater Pre-heat"),
                (8, 100, "Cold Cranking - Maximum Draw"),
                (12, 95, "Extended Cranking - Cold Oil"),
                (15, 60, "Engine Fires - High Idle"),
                (18, 45, "Warming Up - Fast Idle"),
                (25, 35, "Heater Blower + Defrost"),
                (30, 25, "Normal Idle - Warmed Up"),
                (35, 0, "Engine Off")
            ],
            
            'city_driving': [
                (0, 20, "Engine Idle at Light"),
                (5, 45, "Light Acceleration"),
                (10, 35, "Steady 30mph"),
                (15, 15, "Coasting to Stop"),
                (18, 20, "Idle at Light"),
                (22, 60, "Moderate Acceleration"), 
                (28, 40, "Steady 35mph"),
                (35, 25, "Slight Uphill"),
                (40, 15, "Downhill Coast"),
                (43, 20, "Traffic Stop Idle"),
                (48, 0, "Engine Off")
            ],
            
            'highway_cruise': [
                (0, 20, "Idle - On Ramp"),
                (5, 80, "Highway Merge - Full Acceleration"),
                (12, 45, "Settling to 65mph"),
                (20, 40, "Steady Highway Cruise"),
                (35, 50, "Passing Maneuver"),
                (40, 42, "Back to Cruise"),
                (55, 35, "Slight Headwind"),
                (65, 25, "Downhill Grade"),
                (70, 45, "Return to Flat Cruise"),
                (80, 20, "Exit Ramp Deceleration"),
                (85, 0, "Destination Reached")
            ],
            
            'stop_and_go': [
                (0, 20, "Traffic Queue - Idle"),
                (8, 35, "Creep Forward"),
                (12, 20, "Stop - Idle"),
                (18, 40, "Accelerate to 20mph"),
                (25, 25, "Coast"),
                (28, 20, "Stop - Idle"),
                (35, 50, "Quick Acceleration"),
                (40, 30, "Brief Cruise"),
                (45, 15, "Hard Braking Coast"),
                (48, 20, "Extended Idle"),
                (58, 0, "Traffic Clears")
            ],
            
            'mountain_drive': [
                (0, 20, "Base of Hill - Idle"),
                (5, 70, "Start Climb - Heavy Load"),
                (15, 85, "Steep Grade - Maximum Load"),
                (25, 90, "Steepest Section"),
                (30, 75, "Near Summit"),
                (35, 25, "Crest - Engine Braking"),
                (40, 15, "Downhill - Light Load"),
                (50, 10, "Steep Descent"),
                (60, 30, "Bottom - Normal Load"),
                (65, 0, "Destination")
            ],
            
            'towing_heavy': [
                (0, 25, "Loaded - Idle"),
                (5, 95, "Launch with Trailer"),
                (12, 80, "Heavy Acceleration"),
                (20, 65, "Steady Pull - 45mph"),
                (35, 75, "Hill Climb with Load"),
                (45, 85, "Steep Grade Towing"),
                (55, 60, "Crest - Still Loaded"),
                (65, 40, "Downhill - Engine Braking"),
                (75, 55, "Resume Towing Speed"),
                (85, 25, "Destination - Loaded Idle"),
                (90, 0, "Unloaded")
            ],
            
            'accessory_test': [
                (0, 0, "All Systems Off"),
                (3, 5, "Clock/Security Only"),
                (6, 15, "Radio + Lights"),
                (12, 25, "A/C Compressor On"),
                (18, 35, "Heated Seats + Defrost"),
                (25, 45, "All Accessories + Fan High"),
                (32, 30, "Normal Driving Load"),
                (40, 50, "Peak Electrical Load"),
                (48, 20, "Accessories Reduced"),
                (55, 5, "Minimal Load"),
                (60, 0, "All Off")
            ],
            
            'alternator_test': [
                (0, 20, "Engine Idle - No Load"),
                (5, 20, "Idle - Headlights On"),
                (10, 25, "Add Radio"),
                (15, 35, "Add A/C"),
                (20, 45, "Add Rear Defrost"),
                (25, 55, "Add Heated Seats"),
                (30, 65, "Maximum Electrical Load"),
                (40, 40, "Rev to 2000 RPM"),
                (50, 25, "Back to Idle"),
                (55, 20, "Lights Only"),
                (60, 0, "All Accessories Off")
            ],
            
            'battery_drain': [
                (0, 8, "Engine Off - Parasitic Draw"),
                (10, 12, "Door Open - Interior Lights"),
                (15, 8, "Door Closed - Normal Draw"),
                (25, 15, "Remote Start Attempted"),
                (30, 8, "Back to Sleep Mode"),
                (40, 20, "Alarm Armed - Security Active"),
                (50, 8, "Normal Parasitic Draw"),
                (60, 5, "Deep Sleep Mode"),
                (70, 3, "Minimum Draw"),
                (80, 0, "Battery Disconnected")
            ],
            
            'race_profile': [
                (0, 30, "Grid Position - Idle"),
                (3, 100, "Launch - Full Power"),
                (8, 85, "Hard Acceleration"),
                (15, 70, "Top Speed Straight"),
                (20, 40, "Braking Zone"),
                (25, 60, "Corner Exit"),
                (30, 90, "Back Straight"),
                (35, 45, "Technical Section"),
                (40, 95, "Final Sprint"),
                (45, 20, "Cool Down Lap"),
                (50, 0, "Pit Stop")
            ],
            
            'automotive': [
                (0, 0, "Engine Off"),
                (5, 100, "Engine Start (Full Load)"),
                (15, 10, "Idle (Low Load)"),
                (20, 100, "Acceleration (Full Load)"),
                (35, 25, "Coast (Low Load)"),
                (40, 75, "Cruise (Medium-High Load)"),
                (55, 50, "City Driving (Medium Load)"),
                (65, 10, "Traffic Stop (Idle)"),
                (70, 90, "Final Acceleration"),
                (80, 0, "Engine Off")
            ],
            
            'power_cycle': [
                (0, 0, "System Off"),
                (3, 100, "Boot Sequence (100%)"),
                (10, 25, "Standby Mode (25%)"),
                (15, 75, "Active Use (75%)"),
                (25, 10, "Low Power Mode (10%)"),
                (35, 100, "Peak Usage (100%)"),
                (45, 10, "Idle Mode (10%)"),
                (55, 50, "Background Tasks (50%)"),
                (65, 0, "Shutdown")
            ]
        }
        
        if profile_name not in profiles:
            print(f"Unknown profile: {profile_name}")
            print(f"Available profiles: {list(profiles.keys())}")
            return
        
        sequence = profiles[profile_name]
        
        print(f"=== Automotive Profile: {profile_name.upper().replace('_', ' ')} ===")
        print("Time(s),Phase,Duty%,Current(mA),Expected(mA),Error(%)")
        
        test_running = True
        logging_active = True
        
        test_start = utime.time()
        step_index = 0
        self.set_current_percent(sequence[0][1])
        
        try:
            while step_index < len(sequence) - 1:
                current_time = utime.time() - test_start
                
                # Check for next step
                if current_time >= sequence[step_index + 1][0]:
                    step_index += 1
                    new_duty = sequence[step_index][1]
                    description = sequence[step_index][2]
                    
                    print(f"\n--- {description} at {current_time:.1f}s ---")
                    self.set_current_percent(new_duty)
                
                # Measure
                measurement = self.read_current(5)
                self.log_measurement(measurement)
                
                # Display
                current_phase = sequence[step_index][2]
                expected = self.get_expected_current_ma()
                error = ((measurement['current_ma'] - expected) / expected * 100) if expected > 0 else 0
                
                print(f"{current_time:6.1f},{current_phase:>25},{self.current_duty_cycle:6.1f},{measurement['current_ma']:8.2f},{expected:11.2f},{error:8.2f}")
                
                utime.sleep(0.2)
                
                if step_index >= len(sequence) - 1:
                    break
                    
        except MemoryError:
            print("Memory error - stopping test")
        
        self.set_current_percent(0)
        test_running = False
        
        print(f"\n=== Profile '{profile_name.replace('_', ' ').title()}' Complete ===")
        self.print_statistics()
    
    def list_profiles(self):
        """Show available test profiles with descriptions"""
        automotive_profiles = {
            'engine_start': 'Normal engine startup sequence from key-off to idle',
            'cold_start_winter': 'Winter cold start with glow plugs and extended cranking',
            'city_driving': 'Stop-and-go city traffic with lights and acceleration',
            'highway_cruise': 'Highway driving with merge, cruise, and passing',
            'stop_and_go': 'Heavy traffic congestion patterns',
            'mountain_drive': 'Hill climbing and descent with varying loads',
            'towing_heavy': 'Trailer towing with heavy load simulation',
            'accessory_test': 'Electrical accessories load testing',
            'alternator_test': 'Alternator performance under various loads',
            'battery_drain': 'Parasitic draw and battery drain scenarios',
            'race_profile': 'Racing conditions with rapid load changes',
            'automotive': 'Generic automotive cycle (legacy)',
            'power_cycle': 'Generic device power state cycling'
        }
        
        print("\n=== Available Automotive Test Profiles ===")
        for name, description in automotive_profiles.items():
            print(f"{name:18} - {description}")
        print("\nUsage: profile <profile_name>")
        print("Example: profile engine_start")
        print("\nFor detailed usage guide: automotive")
    
    def print_automotive_usage(self):
        """Print detailed usage information for automotive testing"""
        print("""
=== Automotive Profile Usage Guide ===

BASIC ENGINE TESTING:
  profile engine_start     - Test normal startup sequence
  profile cold_start_winter - Test cold weather starting
  
DRIVING SCENARIOS:
  profile city_driving     - Urban stop-and-go traffic
  profile highway_cruise   - Highway driving patterns
  profile stop_and_go      - Heavy traffic conditions
  profile mountain_drive   - Hill climbing/descending
  profile towing_heavy     - Trailer towing simulation

ELECTRICAL SYSTEM TESTING:
  profile accessory_test   - Test all electrical accessories
  profile alternator_test  - Alternator load testing
  profile battery_drain    - Parasitic draw measurement

PERFORMANCE TESTING:
  profile race_profile     - Racing/performance conditions

Each profile simulates realistic current draw patterns that you'd
see in actual automotive electrical systems. Use these to test:
- Battery performance under load
- Alternator charging capability  
- Electrical component behavior
- Wiring harness capacity
- Fuse/relay operation

The current levels (0-100%) represent percentage of your maximum
test current (45.5mA). Scale accordingly for your test setup.

Examples:
  profile engine_start     # Run normal startup test
  profile towing_heavy     # Test heavy load conditions
  profile battery_drain    # Check parasitic draw patterns
""")
    
    def manual_control(self):
        """Interactive manual current control"""
        print("=== Manual Current Control ===")
        print("Enter duty cycle percentage (0-100), or 'q' to quit")
        
        while True:
            try:
                user_input = input("Duty% > ").strip().lower()
                
                if user_input == 'q' or user_input == 'quit':
                    break
                
                duty = float(user_input)
                if 0 <= duty <= 100:
                    self.set_current_percent(duty)
                    
                    # Take measurement
                    measurement = self.read_current()
                    expected = self.get_expected_current_ma()
                    error = ((measurement['current_ma'] - expected) / expected * 100) if expected > 0 else 0
                    
                    print(f"Set: {duty:.1f}%, Measured: {measurement['current_ma']:.2f}mA, Expected: {expected:.2f}mA, Error: {error:.2f}%")
                else:
                    print("Please enter 0-100")
                    
            except (ValueError, EOFError):
                print("Invalid input")
                break
        
        self.set_current_percent(0)
        print("Manual control ended")
    
    def print_statistics(self):
        """Print summary statistics"""
        if not measurement_data:
            print("No data logged")
            return
        
        try:
            currents = [d['m'] for d in measurement_data]
            errors = [d['err'] for d in measurement_data if d['e'] > 0]
            
            if currents:
                avg_current = sum(currents) / len(currents)
                min_current = min(currents)
                max_current = max(currents)
                
                print(f"\n=== Statistics ===")
                print(f"Current Range: {min_current:.2f} - {max_current:.2f} mA")
                print(f"Average Current: {avg_current:.2f} mA")
                
            if errors:
                avg_error = sum(errors) / len(errors)
                max_error = max(abs(e) for e in errors)
                
                print(f"Average Error: {avg_error:.2f}%")
                print(f"Maximum Error: {max_error:.2f}%")
                
            print(f"Total Samples: {len(measurement_data)}")
            print(f"Free memory: {gc.mem_free()} bytes")
            
        except Exception as e:
            print(f"Statistics error: {e}")
    
    def export_csv(self):
        """Export data in CSV format"""
        if not measurement_data:
            print("No data to export")
            return
        
        print("\n=== CSV Data Export ===")
        print("Time,Duty_Percent,Measured_mA,Expected_mA,Error_Percent")
        
        try:
            for data in measurement_data:
                print(f"{data['t']:.2f},{data['d']:.1f},{data['m']:.3f},{data['e']:.3f},{data['err']:.2f}")
        except Exception as e:
            print(f"Export error: {e}")
    
    def clear_data(self):
        """Clear all measurement data"""
        global measurement_data
        measurement_data = []
        gc.collect()
        print("Data cleared and memory freed")

def start_access_point():
    """Start WiFi Access Point mode"""
    global AP_SSID, AP_PASSWORD

    ap = network.WLAN(network.AP_IF)
    ap.active(True)

    # Configure the access point
    ap.config(essid=AP_SSID, password=AP_PASSWORD)

    # Wait for AP to be active
    while not ap.active():
        utime.sleep(0.1)

    ip = ap.ifconfig()[0]
    print(f"Access Point '{AP_SSID}' started")
    print(f"Password: {AP_PASSWORD}")
    print(f"Connect your phone to this WiFi network")
    print(f"Then browse to: http://{ip}")
    print(f"Default IP: 192.168.4.1")

    return ip

def start_web_server(tester):
    """Start the web server"""
    global web_server

    if web_server is not None:
        print("Web server already running")
        return

    try:
        web_server = SimpleWebServer(tester)
        if web_server.start():
            print("Simple web server started")
            print("Ready for phone connections!")
        else:
            print("Failed to start web server")
            web_server = None
    except Exception as e:
        print(f"Web server error: {e}")
        web_server = None

def stop_web_server():
    """Stop the web server"""
    global web_server

    if web_server:
        web_server.stop()
        web_server = None
    else:
        print("Web server not running")

def stop_access_point():
    """Stop the access point"""
    ap = network.WLAN(network.AP_IF)
    ap.active(False)
    print("Access Point stopped")

def show_network_info():
    """Show network connection information"""
    ap = network.WLAN(network.AP_IF)

    if ap.active():
        ip, subnet, gateway, dns = ap.ifconfig()
        print(f"Access Point: {AP_SSID}")
        print(f"Status: Active")
        print(f"IP Address: {ip}")
        print(f"Password: {AP_PASSWORD}")
        print(f"Web Interface: http://{ip}")
        if web_server and web_server.running:
            print("Web Server: Running")
        else:
            print("Web Server: Stopped")
        print(f"\nTo connect:")
        print(f"1. Connect your phone to WiFi '{AP_SSID}'")
        print(f"2. Enter password: {AP_PASSWORD}")
        print(f"3. Browse to: http://{ip}")
    else:
        print("Access Point: Not active")
        print("Use 'phone' command to start phone connectivity")

# Main program
def main():
    tester = VariableCurrentTester()
    
    print("=== Enhanced Automotive PWM Current Tester ===")
    print("Commands:")
    print("  set <0-100>  - Set current percentage")
    print("  read         - Single measurement")
    print("  manual       - Interactive current control")
    print("  sine [dur] [freq] [amp] - Sine wave test")
    print("  step [sec]   - Multi-level step test")
    print("  ramp [sec] [start] [end] - Linear ramp test")
    print("  profile <n> - Run automotive test profile")
    print("  profiles     - List available profiles")
    print("  automotive   - Show automotive usage guide")
    print("  log start/stop - Control data logging")
    print("  stats        - Show statistics")
    print("  export       - Export CSV data")
    print("  clear        - Clear data")
    print("  status       - System status")
    print("  phone        - Start phone connectivity (WiFi AP + Web Server)")
    print("  network      - Show network status")
    print("  stopweb      - Stop web server")
    print("  stopap       - Stop access point")
    print("  recover      - Recover from WiFi bus errors")
    print("  restart      - Restart system")
    print("Ready for automotive testing...")
    
    try:
        console = NonBlockingInput()
        console.show_prompt()

        while True:
            # Handle web requests continuously if server is running
            if web_server and web_server.running:
                web_server.handle_one_request()

            # Check for console input non-blocking
            user_input = console.poll_input()
            if user_input:
                cmd = user_input.lower().split()

                if not cmd:  # Handle empty input
                    console.show_prompt()
                    continue

                # Process command and show new prompt
                process_command(cmd, tester)
                console.show_prompt()

            # Small delay to prevent overwhelming CPU
            utime.sleep_ms(5)

    except KeyboardInterrupt:
        tester.set_current_percent(0)
        print("\nShutdown complete")

def process_command(cmd, tester):
    """Process a single command"""
    global logging_active, test_running, web_server

    try:
        if cmd[0] == "set":
            if len(cmd) > 1:
                try:
                    duty = float(cmd[1])
                    if tester.set_current_percent(duty):
                        print(f"Current set to {duty:.1f}%")
                    else:
                        print(f"Failed to set current to {duty:.1f}%")
                except ValueError:
                    print("Invalid percentage")
            else:
                print("Usage: set <0-100>")

        elif cmd[0] == "read":
            measurement = tester.read_current()
            expected = tester.get_expected_current_ma()
            error = ((measurement['current_ma'] - expected) / expected * 100) if expected > 0 else 0
            print(f"Duty: {tester.current_duty_cycle:.1f}%, Current: {measurement['current_ma']:.2f}mA, Expected: {expected:.2f}mA, Error: {error:.2f}%")

        elif cmd[0] == "manual":
            tester.manual_control()

        elif cmd[0] == "sine":
            duration = int(cmd[1]) if len(cmd) > 1 else 30
            frequency = float(cmd[2]) if len(cmd) > 2 else 0.1
            amplitude = float(cmd[3]) if len(cmd) > 3 else 100
            tester.run_sine_wave(duration, frequency, amplitude)

        elif cmd[0] == "step":
            duration = int(cmd[1]) if len(cmd) > 1 else 60
            tester.run_step_test(duration)

        elif cmd[0] == "ramp":
            duration = int(cmd[1]) if len(cmd) > 1 else 60
            start = float(cmd[2]) if len(cmd) > 2 else 0
            end = float(cmd[3]) if len(cmd) > 3 else 100
            tester.run_ramp_test(duration, start, end)

        elif cmd[0] == "profile":
            if len(cmd) > 1:
                tester.run_custom_profile(cmd[1])
            else:
                print("Usage: profile <profile_name>")
                tester.list_profiles()

        elif cmd[0] == "profiles":
            tester.list_profiles()

        elif cmd[0] == "automotive":
            tester.print_automotive_usage()

        elif cmd[0] == "log":
            if len(cmd) > 1 and cmd[1] == "start":
                logging_active = True
                print("Data logging started")
            elif len(cmd) > 1 and cmd[1] == "stop":
                logging_active = False
                print("Data logging stopped")
            else:
                print(f"Logging: {'ON' if logging_active else 'OFF'}")

        elif cmd[0] == "stats":
            tester.print_statistics()

        elif cmd[0] == "export":
            tester.export_csv()

        elif cmd[0] == "clear":
            tester.clear_data()

        elif cmd[0] == "status":
            print(f"Current Duty Cycle: {tester.current_duty_cycle:.1f}%")
            print(f"Expected Current: {tester.get_expected_current_ma():.2f}mA")
            print(f"Logging: {'ON' if logging_active else 'OFF'}")
            print(f"Test Running: {'YES' if test_running else 'NO'}")
            print(f"Data Points: {len(measurement_data)}/{MAX_DATA_POINTS}")
            print(f"Free Memory: {gc.mem_free()} bytes")

        elif cmd[0] == "memory":
            gc.collect()
            print(f"Memory freed. Available: {gc.mem_free()} bytes")

        elif cmd[0] == "phone":
            print("Starting phone connectivity...")
            start_access_point()
            start_web_server(tester)
            show_network_info()
            print("\nWeb interface is now active and running in background")
            print("Console remains responsive - use 'network' to check status")

        elif cmd[0] == "network":
            show_network_info()

        elif cmd[0] == "stopweb":
            stop_web_server()

        elif cmd[0] == "stopap":
            stop_access_point()

        elif cmd[0] == "recover":
            print("Attempting WiFi recovery...")
            if wifi_recovery():
                print("Recovery successful. Use 'phone' to restart connectivity.")
            else:
                print("Recovery failed. You may need to restart.")

        elif cmd[0] == "restart":
            print("Restarting system in 3 seconds...")
            tester.set_current_percent(0)  # Safety first
            utime.sleep(3)
            restart_system()

        elif cmd[0] == "webtest":
            print("Web server test disabled in non-blocking mode")
            print("Web server now runs continuously in background")

        elif cmd[0] == "help":
            print("Commands: set, read, manual, sine, step, ramp, profile, profiles, automotive, log, stats, export, clear, status, memory, phone, network, stopweb, stopap, recover, restart")

        else:
            print("Unknown command. Type 'help' for commands, 'automotive' for usage guide, or 'phone' for mobile control.")

    except Exception as e:
        print(f"Command error: {e}")

if __name__ == "__main__":
    main()