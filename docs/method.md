# The method

## The problem

In the operating room, a Masimo concentrator collects the data of the devices
(BIS, ventilator, patient monitor) for clinical use. For research we want the
same data, and the waveforms, recorded with VitalRecorder on a separate PC.

Each device has one serial port (or a few), and Masimo already uses it. The
method gives each device's data to both, without changing what Masimo receives.

## Principles

1. **Masimo first.** Masimo receives the same as before, and nothing on the
   research side can stop it. If the research PC is switched off, hangs or is
   unplugged, Masimo carries on.
2. **One host per device.** Only one host talks to each device. The others
   listen or get a copy.
3. **One research PC.** A single PC with VitalRecorder and a USB hub receives
   every device, with one USB-RS232 adapter per device
   ([research_pc.md](research_pc.md)).
4. **The least each device needs.** A passive copy (a Y cable or a splitter,
   with a PC branch that only listens) when that is enough. An active converter (the Raspberry Pi) only when Masimo and
   VitalRecorder need different protocols from the same device.
5. **Compare with the original.** A setup is good when Masimo and VitalRecorder
   get the same as with the device connected directly. This is checked with
   captures and with `.vital` files.
6. **Bench before the operating room.** Everything is tested first without a
   patient. A device connected to a patient is never sent anything its usual
   host does not already send.

## The three techniques

| Technique | When | Device | Status |
| :--- | :--- | :--- | :--- |
| **Protocol converter** (Raspberry Pi) | Masimo and VitalRecorder read the device with different protocols. The Pi is the device's only host and gives each one its own | BIS ([layer 1](layer1_bis.md)) | Tested |
| **Y cable** whose PC branch only listens (no TX, null-modem built in) | Both read the same protocol, but only Masimo may send the device commands. The PC hears the answers and cannot transmit | Maquet/Getinge Servo ventilator ([layer 2](layer2_ventilator.md)) | Tested |
| **Splitter** whose PC branch only listens (no TX) | The same, on the monitor's export link | Dräger Infinity C700 monitor ([layer 3](layer3_monitor.md)) | Bench |

For a new device, ask in this order:

1. Do Masimo and VitalRecorder read the device with the same protocol? If not,
   a converter is needed, as with the BIS.
2. If they do, copy the line to the PC with a branch that only listens: a Y
   cable, as with the Servo, or a splitter, as with the Infinity. The PC cannot
   transmit, so Masimo stays the only host and nothing the PC does reaches the
   device. The PC then receives only what Masimo asks for, and only while it
   asks.

VitalDB's [Hardware Connection Guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2FREADME.md)
gives, for each device, the port, the cable and the VitalRecorder device type
for a direct connection. The method starts from that and adds the sharing with
Masimo.

## Layout of the operating room

```
 BIS (Binary) ──► Raspberry Pi ──┬── ASCII ───────────────────► Masimo concentrator
                                 └── binary with EEG ─────────► research PC

 Servo ventilator ◄──► Y cable ──┬── both ways ───────────────► Masimo concentrator (sends the commands)
                                 └── no TX, null-modem ───────► research PC (listens only)

 Dräger Infinity C700 ◄──► splitter ──┬── both ways ──────────► Masimo concentrator (polls)
                                      └── no TX ──────────────► research PC (listens only)

 Research PC: USB hub, one USB-RS232 adapter per device, and VitalRecorder.
```

## How each layer is validated

1. **On the bench, without a patient,** with a test sensor or a simulator.
   - What Masimo receives through the setup is the same as with the device
     connected directly: same lines or frames, same rate, same handshake lines.
     For the BIS, `bis_ascii_compare` and `bis_binary_compare` in
     [gwi_ma](https://github.com/ramsestein/gwi_ma) check this ([layer1_bis.md](layer1_bis.md#compare-with-the-real-bis)).
   - VitalRecorder records the same as with a direct connection: same tracks
     and values (gwi_ma's `vital_correlator` compares a recording with the
     `.vital`).
   - Induced faults: close VitalRecorder, unplug the PC's adapter, switch the PC
     off. Masimo must carry on. For the BIS also: reboot the Pi, unplug each
     adapter, restart the BIS.
2. **In the operating room,** with Masimo connected and the fallback procedure
   at hand ([operating_room.md](operating_room.md)).

## Safety and regulation

- **Isolation.** Anything connected to the serial port of a device that is
  connected to a patient is galvanically isolated (isolated USB-RS232 adapters
  or an inline RS-232 isolator). The whole is a medical electrical system under
  IEC 60601-1: clinical engineering reviews the setup (isolation, leakage
  currents).
- **In-house manufacturing.** The Pi and the cables are an in-house device under
  article 5.5 of the EU MDR: risk analysis and documentation. For research, with
  the ethics committee's approval.
- **Network.** If the Pi or the PC join the hospital network, with IT
  (IEC 80001-1). The Pi works without a network.
- **Data.** Recordings and captures can carry data that identifies the patient
  (a monitor may send it with its values). They stay on the research PC or the
  study's storage, never in this repository, which is public.
- **Fallback.** Each layer is undone by going back to the original cable
  ([operating_room.md](operating_room.md#fallback)).
