External devices
================

.. automodule:: pslab.external
    :members:
    :undoc-members:
    :show-inheritance:

motor
-----

.. automodule:: pslab.external.motor
    :members:
    :undoc-members:
    :show-inheritance:

BH1750
------

Pass a CircuitPython-compatible bus to the BH1750 light sensor driver::

    import time

    from pslab.bus import busio
    from pslab.external.BH1750 import connect

    sensor = connect(busio.I2C())
    sensor.setRange("1000mLx")
    time.sleep(0.2)  # Allow the first high-resolution measurement to finish.
    print(sensor.getRaw())

Use ``connect(bus, address=0x5C)`` when the sensor's address pin is high.
The driver uses ``writeto`` and ``readfrom_into``; the old ``I.I2C`` bus
with ``writeBulk`` and ``simpleRead`` is no longer supported.

Access to a shared PSLab connection must be serialized by the caller. In
particular, do not read measurements and change the range concurrently from
different threads; the bus adapter's ``try_lock`` and ``unlock`` methods are
placeholders, not synchronization primitives.
