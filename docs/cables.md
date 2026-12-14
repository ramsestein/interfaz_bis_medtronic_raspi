# Cables

Everything runs over RS-232. On DB-9 connectors only three pins are needed:
**2, 3 and 5** (receive, transmit and ground, as seen from a PC). No setup uses
the handshake lines (DTR, RTS, CTS, DSR, DCD, RI), except that the Servo's port
uses XON/XOFF, which travels on the data lines.

VitalDB's
[Hardware Connection Guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2FREADME.md#serial-cables)
uses the same conventions: a straight (direct) cable connects corresponding
pins; a crossover or null-modem crosses transmit and receive; M/F and F/F give
the connector genders; a gender changer does not cross anything. The cable type
cannot be told reliably by its look.

## Who transmits on which pin

| End | Connector | Transmits on | Receives on |
| :--- | :--- | :--- | :--- |
| USB-RS232 adapter, a PC's serial port | Male | 3 | 2 |
| BIS (checked) | Female | 2 | 3 |

Two ends that transmit on different pins join with a straight cable (or plug
into each other, like the adapter into the BIS). Two that transmit on the same
pin need a **null-modem**, which crosses pins 2 and 3 and joins the 5s.

- **Female-female null-modem:** between two male connectors (two adapters, or an
  adapter and the male end of Masimo's cable). With a female-male one, add a
  female-female **gender changer**.
- **Loopback plug:** a connector with pins 2 and 3 joined. On an adapter, what it
  sends comes back: it tests the adapter alone.

**Which pin does a device transmit on?** With the device on, measure with a
multimeter between ground (pin 5) and pins 2 and 3: the transmit pin rests at
about −5 to −12 V; the receive pin is near 0 V.

## Cables of each layer

| Layer | Link | Cable |
| :--- | :--- | :--- |
| 1, BIS | BIS → Pi port 1 | The adapter plugged straight into the BIS (or with a straight cable). Never a crossover: VitalDB warns it can put the BIS into an "Unrecoverable Monitor Exception" |
| 1, BIS | Pi port 2 → Masimo | Female-female null-modem + Masimo's cable that went to the BIS |
| 1, BIS | Pi port 3 → PC | Female-female null-modem between the Pi's adapter and the PC's |
| 2, Servo | Ventilator → Masimo and PC | Y cable on the bottom RS-232 port: one branch to Masimo, both ways; the other, without TX and with the null-modem built in, straight to the PC's adapter |
| 3, Infinity C700 | Monitor ⇄ Masimo, copy to the PC | Splitter on the P2500 export link: the link with Masimo stays as it is; the PC branch has no transmit line |

## Y cable and splitter

Both copy the device ⇄ Masimo link to the PC, and in both the PC branch only
listens: it carries what the device transmits (and ground), and the PC's
transmit line goes nowhere. Masimo stays the only host.

- **Y cable.** One connector on the device and two branches. In the Servo's Y,
  the PC branch has the null-modem crossing built in, so the ventilator's
  transmit line lands on the receive pin of the PC's adapter.
- **Splitter.** The same copy, on the Infinity's export link.

## Isolation

If the device is connected to a patient, anything plugged into its serial port
is isolated: galvanically isolated USB-RS232 adapters, or an inline RS-232
isolator.

## Labels

Every adapter and cable gets a label with its device and end (for example,
"BIS – Pi 1", "Pi 3 – PC"). On the PC, each adapter always in the same hub
socket.
