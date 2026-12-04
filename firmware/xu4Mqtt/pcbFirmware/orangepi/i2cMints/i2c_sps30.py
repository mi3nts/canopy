"""Sensirion SPS30 I2C transport and measurement decoding."""

import math
import struct
import time

from smbus2 import i2c_msg


def crc8(data):
    crc = 0xFF
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = ((crc << 1) ^ (0x31 if crc & 0x80 else 0)) & 0xFF
    return crc


class InvalidFrame(OSError):
    """An I2C read completed but the response failed validation."""


class SPS30:
    ADDRESS = 0x69

    def __init__(self, bus):
        self.bus = bus
        self.split_reads = False

    def _write(self, command, data=b""):
        message = i2c_msg.write(self.ADDRESS, struct.pack(">H", command) + data)
        self.bus.i2c_rdwr(message)

    def _read_words(self, command, word_count):
        command_msg = i2c_msg.write(self.ADDRESS, struct.pack(">H", command))
        response = i2c_msg.read(self.ADDRESS, 3 * word_count)
        if self.split_reads:
            self.bus.i2c_rdwr(command_msg)
            self.bus.i2c_rdwr(response)
        else:
            self.bus.i2c_rdwr(command_msg, response)

        frame = bytes(response)
        if len(frame) != 3 * word_count:
            raise InvalidFrame("Incomplete SPS30 response")
        payload = bytearray()
        for offset in range(0, len(frame), 3):
            word = frame[offset:offset + 2]
            if crc8(word) != frame[offset + 2]:
                raise InvalidFrame(
                    "SPS30 CRC error for command 0x{:04x}, response {}".format(
                        command, frame.hex()
                    )
                )
            payload.extend(word)
        return payload

    def is_sps30(self):
        try:
            return self._read_words(0xD002, 4) == b"00080000"
        except InvalidFrame:
            pass

        # If the adapter returned an invalid response with a repeated START,
        # retry with a STOP between writing the pointer and reading the data.
        self.split_reads = True
        return self._read_words(0xD002, 4) == b"00080000"

    def start(self):
        # Stop any measurement left running after an unclean restart.
        self.stop()
        output_format = b"\x03\x00"  # Big-endian IEEE 754 floats.
        self._write(0x0010, output_format + bytes([crc8(output_format)]))

    def stop(self):
        self._write(0x0104)
        time.sleep(0.020)

    def read(self):
        ready = self._read_words(0x0202, 1)
        if ready != b"\x00\x01":
            return None

        values = struct.unpack(">10f", self._read_words(0x0300, 20))
        if any(not math.isfinite(value) or value < 0 for value in values):
            raise OSError("Invalid SPS30 measurement")
        return values
