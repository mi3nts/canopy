#!/usr/bin/env python3
"""Discover an SPS30 on the Orange Pi and publish readings through MINTS."""

import datetime
import errno
import glob
import logging
import signal
import time
from collections import OrderedDict

from smbus2 import SMBus

from i2cMints.i2c_sps30 import SPS30


SENSOR_NAME = "SPS30"
WARMUP_SECONDS = 30
RETRY_SECONDS = 10
SAMPLE_TIMEOUT_SECONDS = 10
POLL_INTERVAL_SECONDS = 0.25
NO_ACK_ERRORS = (errno.ENXIO, getattr(errno, "EREMOTEIO", errno.ENXIO))
LOGGER = logging.getLogger(SENSOR_NAME)


def discover():
    # Include hardware, bit-banged, and mux child adapters exposed by Linux.
    adapters = glob.glob("/dev/i2c-*")
    buses = sorted(int(path.rsplit("-", 1)[1]) for path in adapters
                   if path.rsplit("-", 1)[1].isdigit())
    for number in buses:
        bus = None
        try:
            bus = SMBus(number)
            sensor = SPS30(bus)
            if sensor.is_sps30():
                LOGGER.info(
                    "Found SPS30 at 0x%02x on /dev/i2c-%d (%s reads)",
                    SPS30.ADDRESS, number, "split" if sensor.split_reads else "combined",
                )
                return sensor
        except OSError as error:
            # A NACK is expected on adapters without an SPS30.
            if error.errno not in NO_ACK_ERRORS:
                LOGGER.warning("Could not probe /dev/i2c-%d: %s", number, error)
        if bus is not None:
            bus.close()
    return None


def measurement_fields(timestamp, values):
    pm1, pm25, pm4, pm10, nc05, nc1, nc25, nc4, nc10, typical_size = values

    # SPS30 reports cumulative counts per cm³ above 0.3 µm. Difference the
    # thresholds for IPS7100-style bins and convert to counts per liter.
    # Small negative differences from sensor output are clipped to zero.
    # SPS30 has a 4 µm edge, so its pc10_0 bin spans 4–10 µm.
    return OrderedDict([
        ("dateTime", str(timestamp)),
        ("pc0_5", nc05 * 1000),
        ("pc1_0", max(0.0, nc1 - nc05) * 1000),
        ("pc2_5", max(0.0, nc25 - nc1) * 1000),
        ("pc4_0", max(0.0, nc4 - nc25) * 1000),
        ("pc10_0", max(0.0, nc10 - nc4) * 1000),
        ("pm1_0", pm1),
        ("pm2_5", pm25),
        ("pm4_0", pm4),
        ("pm10_0", pm10),
        ("typicalParticleSize", typical_size),
    ])


def monitor(sensor, publish):
    sensor.start()
    LOGGER.info("Warming up for %d seconds", WARMUP_SECONDS)
    time.sleep(WARMUP_SECONDS)

    last_sample = time.monotonic()
    while True:
        try:
            values = sensor.read()
        except OSError as error:
            if time.monotonic() - last_sample >= SAMPLE_TIMEOUT_SECONDS:
                raise
            LOGGER.debug("Skipping failed read: %s", error)
            values = None

        if values is not None:
            timestamp = datetime.datetime.now()
            try:
                publish(timestamp, SENSOR_NAME, measurement_fields(timestamp, values))
            except OSError as error:
                LOGGER.error("Could not write measurement: %s", error)
            last_sample = time.monotonic()
        elif time.monotonic() - last_sample >= SAMPLE_TIMEOUT_SECONDS:
            raise OSError("SPS30 stopped returning fresh measurements")

        time.sleep(POLL_INTERVAL_SECONDS)


def main():
    from mintsXU4 import mintsSensorReader as mSR

    while True:
        sensor = discover()
        if sensor is None:
            LOGGER.warning("No SPS30 at 0x%02x on available I2C adapters", SPS30.ADDRESS)
        else:
            try:
                monitor(sensor, mSR.sensorFinisher)
            except OSError as error:
                LOGGER.warning("Restarting SPS30 discovery: %s", error)
            finally:
                try:
                    sensor.stop()
                except OSError as error:
                    LOGGER.debug("Could not stop SPS30: %s", error)
                finally:
                    sensor.bus.close()
        time.sleep(RETRY_SECONDS)


def terminate(_signum, _frame):
    raise SystemExit(0)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    signal.signal(signal.SIGTERM, terminate)
    try:
        main()
    except KeyboardInterrupt:
        pass
