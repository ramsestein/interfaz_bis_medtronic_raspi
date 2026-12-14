# Método Clínic documentation

## The method

| Document | Contents |
| :--- | :--- |
| [method.md](method.md) | The problem, the principles, the three techniques, how to choose one for a new device, validation and safety |
| [layer1_bis.md](layer1_bis.md) | Medtronic BIS: the Raspberry Pi as protocol converter, and how to install, set up and run its software (this repository) |
| [layer2_ventilator.md](layer2_ventilator.md) | Maquet/Getinge Servo ventilator: the Y cable whose PC branch only listens |
| [layer3_monitor.md](layer3_monitor.md) | Dräger Infinity C700 monitor: the splitter whose PC branch only listens |
| [cables.md](cables.md) | Pins, null-modems, gender changers, Y cables, splitters and isolation |
| [research_pc.md](research_pc.md) | The PC that records everything: adapters, Windows and VitalRecorder |
| [operating_room.md](operating_room.md) | Before, during and after the case, what to do if something fails, and fallback |

## Protocols and development

How the BIS protocols were reverse engineered, the tools used and the work plan
are in [gwi_ma](https://github.com/ramsestein/gwi_ma):

| Document | Contents |
| :--- | :--- |
| [bis_ascii.md](https://github.com/ramsestein/gwi_ma/blob/main/docs/protocols/bis_ascii.md) | The BIS ASCII output (what Masimo reads), field by field |
| [bis_binary.md](https://github.com/ramsestein/gwi_ma/blob/main/docs/protocols/bis_binary.md) | The BIS binary output (what VitalRecorder reads): frames, start request, EEG and values |
| [tools.md](https://github.com/ramsestein/gwi_ma/blob/main/docs/development/tools.md) | The reverse-engineering tools and what each is for |
| [plan.md](https://github.com/ramsestein/gwi_ma/blob/main/docs/development/plan.md) | The work plan of the BIS bridge: phases, decisions and open items |

## External references

- VitalDB, [Hardware Connection Guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2FREADME.md)
  and its guides for the
  [BIS VISTA](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fbrain_monitors%2Fmedtronic_bis_vista.md),
  [Servo ventilators](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fmechanical_ventilators%2Fmaquet_servo.md)
  and [Infinity C500 / C700](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fpatient_monitors%2Fdrager_infinity_c500.md).
- VitalDB, [Supported Devices](https://vitaldb.net/docs/?documentId=VitalRecorder%2FSupported_Devices.md).
