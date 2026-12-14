# In the operating room

## Before the case

1. **Pi (layer 1).** On, with the service running or the bridge inside `tmux`.
   The status line shows about 862 B/s in, EEG 8/s, values 1/s and `malas 0` (no
   bad frames). Over SSH with the service: `journalctl -u bis-bridge -f`.
2. **Masimo.** Shows the BIS, the ventilator and the monitor.
3. **VitalRecorder.** Open, with the three devices receiving: the BIS EEG, the
   ventilator's values and the monitor's values.
4. Start recording.

## During the case

- Do not unplug adapters or cables. If one of the Pi's comes loose, the Pi
  reopens it by itself when it is back.
- `BIS -` on the Pi, or dashes on Masimo, is the monitor not computing the BIS
  (poor sensor signal), not a fault of the setup.

## After the case

- Stop the recording and save the `.vital` where the study says.
- The Pi can stay on with the service.

## If something fails

| Symptom | Layer | What to do |
| :--- | :--- | :--- |
| Masimo without BIS | 1 | The Pi's status line. If the Pi does not respond, layer 1 fallback |
| VitalRecorder without BIS, Masimo fine | 1 | The PC's adapter and port 3's null-modem. Masimo does not depend on them: the case can go on |
| Masimo without ventilator | 2 | Layer 2 fallback |
| VitalRecorder without ventilator, Masimo fine | 2 | That Masimo is reading the ventilator (the PC only hears its answers), the PC branch's adapter, and its COM port and device type in VitalRecorder |
| Masimo without monitor | 3 | Layer 3 fallback |
| VitalRecorder without monitor, Masimo fine | 3 | That Masimo is reading the monitor (the PC only hears its answers), and the COM port in VitalRecorder |

The rule: if Masimo loses a device, go back to that device's original cable. If
only VitalRecorder loses it, the case goes on and it is checked afterwards.

## Fallback

Each layer goes back to how it was before the setup:

| Layer | How |
| :--- | :--- |
| 1, BIS | Masimo's cable straight to the BIS, and the BIS serial protocol back to ASCII (on BIS VISTA a change of protocol needs a power cycle). VitalRecorder loses the BIS |
| 2, Servo | Remove the Y and put back the ventilator's original cable to Masimo |
| 3, Infinity C700 | Remove the splitter and put back the monitor's original cable to Masimo |

Keep the original cables in the operating room.
