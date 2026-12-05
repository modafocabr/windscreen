# NASA Clipper Tactical Wind → Signal K: what works, what doesn't

*[Versão em português](nasa-clipper-tactical-nmea.pt-BR.md)*

Getting the wind out of a **NASA Marine Clipper** wind instrument and into Signal K / OpenPlotter is a classic dead end on forums. The instrument *does* talk NMEA 0183, but its output is not a standard RS-422 signal, and many common interfaces simply refuse to decode it.

This page documents everything we tried aboard S/V *Sailing Utopia* in 2026, including the failures, so you don't have to repeat them.

**TL;DR:** an **isolated USB↔RS-422 converter** with the NASA **blue wire on the receiver's negative input (RB / RX−)**, the **black wire on signal ground (PE)**, and **RA (RX+) jumpered to PE**. Then add a Signal K NMEA 0183 serial connection at **4800 baud** with **"Remove NULL characters" ON**.

![Wiring](img/wiring.svg)

---

## 1. Our exact hardware

| Item | Model / details |
|---|---|
| Wind instrument | **NASA Marine Clipper Tactical Wind System**: **TWS-1** masthead sensor + Clipper True Wind display. **3-wire** masthead cable (red / black / blue), 20 m |
| NASA power | 12 V from a **Victron Orion-Tr 12/12-9A (110W) isolated** DC-DC converter (instrument 0 V is galvanically separate from the boat's negative) |
| Computer | **Raspberry Pi 4 Model B**, OpenPlotter, Raspberry Pi OS (Debian, kernel 6.1.21-v8+, X11/LXDE), Python 3.9.2 |
| Data server | Signal K server |
| Screens | Official Raspberry Pi **7" DSI** touch display (800×480) + a **Cello C2224WS-TRAV** 12 V TV on HDMI (1920×1080) |
| Serial HAT (tried, failed for the NASA) | **GeDaD MCS v1.5** (Marine Control Server), 6 serial RS-422 ports (SC16IS752 UART, LTC2850 transceivers) |
| NMEA multiplexer (tried, failed for the NASA) | **ShipModul MiniPlex-41BT** |
| GPS source | **McMurdo Smartfind M10** AIS class B, GPS antenna AMEC GA-22 (see section 5) |
| **Interface that worked** | **Waveshare USB TO RS485/422 Industrial Grade Isolated Converter**, **SKU 23949**, FT232RL + SP485EEN. Bought on Amazon.it, **ASIN B0BTBR71PC**, €29.99 (Nov 2026) |

## 2. The NASA output, as we measured it

From the [NASA manual](https://manualmachine.com/nasamarine/tws1/20797927-user-manual): the TWS-1 sends **NMEA 0183, sentence MWV**, with **ten updates every second**. The masthead cable has three wires:

| Wire | Function |
|---|---|
| **Red** | +12 V supply |
| **Black** | 0 V, also the NMEA reference |
| **Blue** | NMEA data out (MWV) |

The manual says to connect a display's **NMEA+ to blue** and, if there is an NMEA reference input, to black.

What we observed on the bench:

- **Single-ended** signal on the blue wire, referenced to black. With a multimeter we read about **5.7 V** on the blue wire in an early session, and **2.10–2.12 V** at the NASA connector assembly with data flowing in a later one (a DC meter only shows an average of the bit stream, so treat these as rough). At the MCS terminals, at the other end of the cable run, we still read **2.09 V**, so cable losses were not an issue.
- **4800 baud, 8N1**, about **10 sentences per second**.
- **Polarity is inverted compared with what RS-422 / opto inputs expect.** On a differential receiver, the blue wire must go to the **negative** input. This matches [another TWS owner's report](https://forum.openmarine.net/showthread.php?tid=4527): BLUE→RXD− worked, BLUE→RXD+ (as the manual suggests) did not.
- Each sentence is preceded by a **NUL byte (0x00)**. Raw capture (`cat -v` shows the NUL as `^@`):

  ```
  ^@$WIMWV,21,R,9.8,N,A*0F^M
  ^@$WIMWV,20,R,9.6,N,A*00^M
  ^@$WIMWV,14,R,9.7,N,A*06^M
  ```

  Talker `WI`, `R` = relative (apparent), speed in `N` = knots, `A` = valid. **The checksums are correct** (we verified them). Signal K's **"Remove NULL characters"** option handles the NUL byte.
- Other Clipper owners report sentences starting with a `+` character ([Segeln-Forum](https://www.segeln-forum.de/thread/85160-nmea0183-windgeber-protokoll-blackbox-dummy-frage/)) and, in [another thread](https://www.segeln-forum.de/thread/83264-avnav-nasa-clipper-wind-%C3%BCber-nmea-einbinden/), checksums computed including the leading `$`, which is against the spec. **Our TWS-1 did neither.** If yours does, disable "Validate checksum" in the Signal K connection.

> ⚠️ **Careful when wiring.** On the TWS-1, momentarily shorting **blue to black with power on resets the "dead ahead" calibration**. The manual uses exactly that to calibrate. Power the instruments **off** before touching the blue wire. If it happens, recalibrate: vane pointing dead ahead (or the boat lying head-to-wind at anchor), touch a wire between the blue and black screws for a moment, remove it.

## 3. What did NOT work

### 3.1 ShipModul MiniPlex-41BT input

The MiniPlex-41BT listener inputs are **galvanically isolated** and fixed at **4800 baud** (manual: input resistance >800 Ω). The manual says to wire a single-ended talker with data → `a` and ground → `b`. We did exactly that on In2.

**Result:** the MiniPlex's own monitor (MPX-Config) showed **zero `$WIMWV` sentences**, while the other inputs (AIS/GPS) were fine and there was no overflow. We did not investigate further. Our reading is that the NASA's weak, inverted single-ended output simply doesn't drive this input stage.

(The MiniPlex is still part of the system in the other direction: it feeds GPS to the NASA display for true wind. See [section 5](#5-gps-true-wind-on-the-display-position-for-windscreen).)

### 3.2 GeDaD MCS v1.5 RS-422 port, direct

The MCS v1.5 serial ports use an SC16IS752 UART and RS-422 transceivers marked **LT 2850** (LTC2850). Next to each port's terminals there is an SMD resistor across A/B (R39, R40, R41… in the photo). With the board unpowered we measured about **110 Ω** across one port, consistent with a **120 Ω termination**, and we found **no jumper** to disable it.

![MCS v1.5 termination resistors](img/mcs-v1.5-termination-120r.jpg)

What we saw:

| Wiring on the MCS port | Result |
|---|---|
| First attempt (Sept 2026), port at 4800 baud | RX LED blinking, but `cat -v` only showed bytes with the high bit set (`M-…`), the typical sign of an inverted signal |
| Blue → A−, black → B+ (no GND) | 2.09 V across the port, NASA display OK, but **RX LED dark** and nothing in `cat` |
| Blue → B+, black → A− | RX LED **solid on**, and the **NASA display lost wind and GPS** |

The signal clearly reached the port. We never pinned down the exact mechanism. Our best guess is a combination of the receiver's bias network and the NASA 0 V being tied to other references (the MiniPlex Out2 B and the Pi ground through the MCS). We stopped testing because it was disturbing the instrument. The usual fix for Clipper instruments on RS-422 inputs is a signal-conditioning stage (see the converter in 4.3).

### 3.3 Things that don't fit

- **PICAN-M or other HATs:** the Pi's GPIO header is already taken by the MCS, so a second HAT was not an option for us.

## 4. What worked: isolated USB↔RS-422

### 4.1 Wiring

**Waveshare USB TO RS485/422 Isolated Converter (SKU 23949).** Its terminals are labeled `PE TA TB RA RB`, and **PE is signal ground**.

| NASA | Waveshare |
|---|---|
| **Blue** (NMEA out) | **RB** (receive −) |
| **Black** (0 V) | **PE** (signal ground) |
| — | **RA jumpered to PE** |
| — | TA, TB unused |

![Waveshare terminals](img/waveshare-terminals.jpg)

Notes:

- **With RA left floating we got nothing** (RXD LED dark). **Jumpering RA to PE made the data appear immediately.** Ground RA, don't leave it floating.
- The board has a **120 Ω termination jumper** inside the case. Waveshare's own wiki contradicts itself about the factory default. **Check it without opening the case:** unplug USB and measure ohms between **RA and RB**. **OL/open means termination off (what you want)**; ~120 Ω means open the case and move the termination jumper to NC (Waveshare FAQ). Ours measured open.
- There is **no 485/422 mode jumper**. You select RS-422 just by using the RA/RB terminals.
- The NASA display keeps working in parallel on the same blue/black pair.
- **Isolation matters.** It keeps the NASA's 0 V separate from the Pi's ground, which is exactly what bit us on the MCS.
- The converter is full-duplex. **TA/TB** could later *send* NMEA (for example GPS from Signal K into the NASA, referenced to PE) and free the MiniPlex.

### 4.2 Linux / Signal K setup

The FT232RL uses the in-kernel **ftdi_sio** driver, so there is nothing to install:

```bash
dmesg | grep -i -E "ftdi|ttyUSB"
# ... FTDI USB Serial Device converter now attached to ttyUSB0

# quick look at the raw data (instruments ON)
stty -F /dev/ttyUSB0 4800 raw
stdbuf -o0 cat -v /dev/ttyUSB0
```

**Give it a stable name.** `ttyUSB0` can change if you plug in other USB serial devices:

```bash
udevadm info -a -n /dev/ttyUSB0 | grep -m1 'ATTRS{serial}'
#   ATTRS{serial}=="XXXXXXXX"
echo 'SUBSYSTEM=="tty", ATTRS{idVendor}=="0403", ATTRS{serial}=="XXXXXXXX", SYMLINK+="ttyOP_wind"' \
  | sudo tee /etc/udev/rules.d/99-wind.rules
sudo udevadm control --reload-rules && sudo udevadm trigger && sudo udevadm settle
ls -l /dev/ttyOP_wind
```

**Signal K** (Admin UI → Server → Data Connections → Add):

| Field | Value |
|---|---|
| Data Type | NMEA 0183 |
| NMEA 0183 Source | Serial |
| Serial port | `/dev/ttyOP_wind` |
| Baud rate | 4800 |
| ID | `wind` |
| Validate Checksum | ON (our TWS-1 checksums are valid) |
| **Remove NULL characters** | **ON** |

Then check the Data Browser for `environment.wind.angleApparent` (radians) and `environment.wind.speedApparent` (m/s). **The instruments must be powered**, or there is simply nothing to see.

### 4.3 Other approaches reported by the community

- **Other USB↔RS-422 adapters:** a [DTech USB2 RS422/RS485 worked for a Tactical Wind](https://forum.openmarine.net/showthread.php?tid=4527) with BLACK→GND and BLUE→RXD− (BLUE→RXD+ did not work).
- **Digital Yacht NMEA to USB adaptor:** one owner [reports connecting a 3-wire NASA Clipper masthead to OpenPlotter on a Pi 4 with it](https://forum.openmarine.net/showthread.php?tid=3211) (the thread doesn't show the data on the Pi).
- **DIY level converter**: the [Open-Boat-Projects RS422 converter for Clipper wind](https://open-boat-projects.org/en/rs422-konverter-fuer-nasa-clipper-windinstrumente/) uses an LM358 (both comparators for one channel) plus a 7805, powered from the instrument. It turns the unipolar 5 V signal into a proper differential pair (A+/A−) that can drive an RS-422 input such as the MCS.

## 5. GPS: true wind on the display, position for windscreen

The wind setup also uses GPS, from the **McMurdo Smartfind M10** AIS transponder (GPS antenna AMEC GA-22). The M10 has two NMEA 0183 ports: **#1** on the gray (TX+) / yellow (TX−) wires and **#2** on the brown (TX+) / blue (TX−) wires. The manual's factory defaults are #1 at 38400 and #2 at 4800 baud, and the baud rates are configurable; **ours run the other way round: #1 at 4800, #2 at 38400**. The M10 transmits RMC and GGA among other sentences. We use both ports:

![System](img/system.svg)

| From | To | What for |
|---|---|---|
| M10 #1 (gray/yellow, 4800) | MiniPlex-41BT **In1** | GPS into the multiplexer |
| MiniPlex **Out2 A** (4800) | NASA connector assembly, **"NMEA INPUT FROM LOG OR GPS"** | true wind on the Clipper True Wind display |
| MiniPlex **Out2 B** | NASA 0 V | reference for that single-ended input |
| M10 #2 (brown/blue, 38400) | MCS v1.5 serial port `/dev/ttySC3` → Signal K at 38400 | position, SOG (and AIS) in Signal K |

Notes:

- The MiniPlex must be in **Hub mode**: per its manual, only in Hub mode does Out2 carry the data from the In ports. Out2 is fixed at 4800 baud, and the NASA display accepted it at that speed.
- **Our Out2 wiring is not the MiniPlex manual's single-ended method.** For a single-ended listener the manual says: data on **A**, **B** unconnected, and the multiplexer's **Com** terminal to the instrument ground. Our Out2 also feeds the ICOM differentially (A and B), so B is in use anyway, and the NASA's 0 V goes to **B** instead of Com. It works: true wind shows on the display. The manual's way would tie the NASA's 0 V to the MiniPlex Com terminal; the manual describes only the MiniPlex *inputs* as isolated, so that could join the NASA's isolated supply to the boat's negative. We haven't tested it.
- The NASA manual only says the display shows true wind "when connected to a log or GPS"; it doesn't list the sentences it reads. With GPS, the boat speed is SOG (over ground), so with current the true wind is over ground, not through the water.
- A MiniPlex talker port can drive up to four listeners (manual). Ours drives the NASA input and, in parallel, the GPS input of the **ICOM IC-M423G** VHF radio.
- The MiniPlex is **not** connected to the Pi. Wind reaches the Pi only through the Waveshare (section 4), GPS only through the MCS.
- **What windscreen does with GPS** (optional): `navigation.position` sets the sun elevation for the automatic night mode and is saved with each record; `navigation.speedOverGround` below 0.6 kn shows the "at anchor · apparent ≈ true" badge. Without GPS, everything else works and night mode uses a fixed position.

## 6. Troubleshooting checklist

1. **Instruments powered?** The NASA display must be showing wind.
2. **Converter seen by Linux?** Check `dmesg`.
3. **RXD LED blinking?** If not: is RA tied to PE? Is blue on RB (not RA)?
4. **Termination off?** RA–RB should measure open with USB unplugged.
5. **Raw data:** `stty -F /dev/ttyUSB0 4800 raw; stdbuf -o0 cat -v /dev/ttyUSB0`. Use `stdbuf -o0`: without it `cat -v` buffers output and can look empty.
6. **Nothing in Signal K but `cat` shows `$WIMWV`?** Turn on "Remove NULL characters". If yours sends a `+` prefix or non-standard checksums, also try with "Validate Checksum" off.
7. **Garbage characters?** Wrong baud rate (it must be 4800) or polarity: move the blue wire to the other receive terminal and tie the free one to PE.

## 7. References

**Manuals and datasheets**
- NASA Marine, *Clipper Tactical Wind System* manual (TWS-1): wiring, 10 updates/s, MWV, "dead ahead" calibration. [Online copy](https://manualmachine.com/nasamarine/tws1/20797927-user-manual)
- ShipModul, *MiniPlex-41BT NMEA-0183 multiplexer Manual* (V2.0, firmware 2.8.1): isolated inputs fixed at 4800 baud, single-ended talker wiring, input resistance >800 Ω; Out2 routing in Hub mode; a talker port drives up to four listeners.
- McMurdo, *Smartfind M10* user manual: cable colours and factory baud rates of NMEA ports #1/#2 (§2.6), configurable baud rates (§2.7), supported sentences (§5.4).
- GeDaD, *MCS Marine Control Server* quick launch (SC16IS752 UARTs). [ManualsLib](https://www.manualslib.com/manual/1836033/Gedad-Mcs.html)
- Waveshare, *USB TO RS485/422* wiki: terminal labels (PE, TA, TB, RA, RB), 120 Ω jumper (the page states both "disabled by default" and "turned on by default"; the FAQ says to move the jumper to NC), LEDs. [Wiki](https://waveshare.com/wiki/USB_TO_RS485/422) · [Product page, SKU 23949](https://www.waveshare.com/product/usb-to-rs485-422.htm)

**Community reports**
- OpenMarine forum, Tactical Wind on a DTech USB RS422 adapter (BLUE→RXD−): [tid=4527](https://forum.openmarine.net/showthread.php?tid=4527)
- OpenMarine forum, NASA Clipper masthead on a Pi 4 with a Digital Yacht adaptor: [tid=3211](https://forum.openmarine.net/showthread.php?tid=3211)
- Segeln-Forum, Clipper sentences starting with `+`: [thread 85160](https://www.segeln-forum.de/thread/85160-nmea0183-windgeber-protokoll-blackbox-dummy-frage/)
- Segeln-Forum, Clipper checksum computed including `$`: [thread 83264](https://www.segeln-forum.de/thread/83264-avnav-nasa-clipper-wind-%C3%BCber-nmea-einbinden/)
- Open-Boat-Projects, RS422 converter for NASA Clipper wind instruments (LM358 + 7805): [article](https://open-boat-projects.org/en/rs422-konverter-fuer-nasa-clipper-windinstrumente/)

Everything else on this page (voltages, LED behaviour, raw captures, what worked and what didn't) is our own measurement aboard *Sailing Utopia*.
