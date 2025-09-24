import machine
import network
import utime

def wifi_recovery():
    """Recovery function for WiFi bus errors"""
    print("WiFi recovery initiated...")

    try:
        # Disable both WiFi interfaces
        sta = network.WLAN(network.STA_IF)
        ap = network.WLAN(network.AP_IF)

        sta.active(False)
        ap.active(False)

        # Wait for interfaces to shut down
        utime.sleep(2)

        # Force garbage collection
        import gc
        gc.collect()

        print("WiFi interfaces reset. Restarting...")
        return True

    except Exception as e:
        print(f"WiFi recovery failed: {e}")
        return False

def restart_system():
    """Soft restart the system"""
    print("Performing soft restart...")
    machine.soft_reset()