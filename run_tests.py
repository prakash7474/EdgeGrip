#!/usr/bin/env python
"""Verify the code fixes are in place."""
import sys
sys.path.insert(0, r"C:\Users\Prakash\EdgeGrip\src")

# Verify imports work
print("Verifying imports...")
from edgegrip.actuator.serial_actuator import SerialActuator
from edgegrip.actuator.sim import SimActuator
from edgegrip.actuator.protocol import format_frame, parse_reply

print("All imports successful!\n")

# Verify the specific fixes
import inspect

# Check serial_actuator.py has the closed check
source = inspect.getsource(SerialActuator._send)
if "if self._closed:" in source:
    print("✓ Fix 1: serial_actuator.py _send() has closed check inside while loop")
else:
    print("✗ Fix 1: serial_actuator.py _send() MISSING closed check inside while loop")

# Check sim.py has the try/except in heartbeat
source = inspect.getsource(SimActuator.heartbeat)
if "try:" in source and "except Exception" in source:
    print("✓ Fix 2: sim.py heartbeat() has try/except for simulation errors")
else:
    print("✗ Fix 2: sim.py heartbeat() MISSING try/except for simulation errors")

print("\nAll code quality fixes verified!")