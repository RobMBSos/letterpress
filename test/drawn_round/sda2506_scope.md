# Siemens SDA 2506-5 EEPROM

[Siemens Preliminary Data](https://www.datasheetarchive.com/?q=sda2506-5),
pp. 16-18, 21, 23-24. Controller drives clock Φ and /CE. Shared D needs a
pull-up, 5 V interfacing and release for the EEPROM's open-drain readout.
TP grounded, TG open. Factory total erase via TP is outside these wires.

With /CE high shift LSB first, optionally eight data bits, then seven address
bits and CB. CB=0 reads, CB=1 programs. Lower /CE with Φ low. For read
send eight clocks and read D0..D7 following falling edges. /CE high releases
D. For programming hold D high (erase to FF) or low (write zeroes) from
selection through one start pulse. Programming runs from its fall to /CE
high. Erase then write, either reloading the word or retaining the same
16-bit register and reselecting with D low without shifting.

At 25 C, in us, Φ high 2.5..60, low >=5, /CE to Φ >=5, /CE to D >=2.5,
rise/fall <=1. Table p. 21 specifies D stable 2.5 before and after falling
Φ, p. 23 draws tHD around the rise. Keep input stable across both. tDD
is listed as a minimum 2.5 after fall with no maximum. Use the illustrated
2.5 us for the device. Each erase and write takes 10..20 ms.

sigrok 0.5.3 sda2506 reads commands on rises, labels address, CB, read,
erase, write and bytes. It ignores programming timing and output enables.
Its read delay uses an inverse sample rate and can sample too early.

## Works means

- Controller reads random initial bytes, erases, writes and reads back
  random locations. Show both separate and retained-register programming.
- The device sees legal timing, release and data. Unrelated bytes survive.
  The controller reports each reply. sigrok reads all commands and bytes.

## Works in part means

- A subset of these operations or one programming sequence passes the same
  checks, or a valid trace exposes a decoder fault. Name the omission.
