"""Physical cluster registry; profile-specific calibration lives here."""
PROFILES = {'bmw-e90-diesel': {'name':'BMW E90 diesel · UK (mph)', 'firmware':'firmware/e90/e90.ino', 'fqbn':'arduino:avr:leonardo', 'max_rpm':6000, 'can_kbps':100, 'cs':9, 'oscillator_mhz':16}}
DEFAULT_PROFILE = 'bmw-e90-diesel'

def map_rpm(rpm, limit, mode='direct', source_max=8000):
    if mode == 'scaled': rpm = rpm * limit / max(source_max, 1)
    return min(limit, max(0, round(rpm / 10) * 10))
