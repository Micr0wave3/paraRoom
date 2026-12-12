# paraRoom bring-up

Work through these steps in order and don't skip ahead. Each step is safe only if the steps before it passed. Test points: rails are TP101–TP109 and buses are TP601–TP609. They sit in two rows to the right of the xcore.

Before you start, do the resistance checks at the end of [assembly.md](assembly.md). **Leave the monitors unplugged** until step 8.

## 1. First power, flash still blank

Power the board from a USB power meter, or from a 5 V bench supply set to a 300 mA limit and fed in through a USB-C breakout.

| Check | Expect |
|---|---|
| Current at plug-in | A soft ramp; no hiccup from the PC port's overcurrent protection |
| Current after 1 s | 80–200 mA (xcore boots nothing, codec in power-down) |
| TP101 VBUS | 4.75–5.25 V |
| TP102 5V_SYS | VBUS − 0.3…0.5 V (Schottky drop) |
| TP103 3V3_D | 3.30 V ± 3 % |
| TP104 1V8 | 1.80 V ± 3 % |
| TP105 0V9 | 0.90 V (0.855–0.945 V) |
| TP106 3V3_A | 3.30 V ± 3 % |
| TP107 +5V_A | ≈ 5V_SYS |
| TP108 −5V_A | −(5V_SYS) + 0.2…0.5 V |
| TP609 VBUS_OK | ≈ VBUS (supervisor output high) |
| Relays | silent: all open |

**If 0V9 is missing:** check that 1V8 is up, since it enables the buck through R and C at BUCK_EN. Then check L101's solder joints.

**If the current is high:** a part is hot. Find it by touch, or with IPA evaporation.

## 2. JTAG

Plug the XTAG4 into J201 (pin 1 marked) and open the XTC command prompt:

```powershell
xrun -l
```

The list must show one XU316 device. If it is not listed, check the 24 MHz crystal (Y201) joints, RST_N (pull-up to 1V8), and the bridges on U201's left side, where TDI/TDO/TMS/TCK are.

## 3. Flash the firmware

```powershell
cd firmware
xmake -C build
xflash --factory bin\paraRoom.xe --boot-partition-size 0x100000
```

Unplug the XTAG4 and power-cycle the board. From here on:
- MCLK (TP601) is 24.576 MHz.
- BICK (TP602) is 3.072 MHz.
- LRCK (TP603) is 48 kHz.
- After about 1 s the pair A relays (K501, K502) click and the A LED lights.

**If the relays never click,** the codec did not come up: the firmware retries every 200 ms.
- With a scope on TP607/TP608 (I2C), you should see writes to address 0x10 that are acknowledged.
- Check U301's joints and CODEC_PDN.
- `python -m pararoom state` shows `live: none` while the codec is down.

## 4. USB

Connect the board to the PC directly (no XTAG):

```powershell
cd tools
python -m pararoom info
```

It prints the firmware version, 48000 Hz and the state. In Device Manager the box shows up as "paraRoom room correction" under Universal Serial Bus devices, using WinUSB, with no driver install.

**If it does not enumerate:** check J101 orientation, U101 (USBLC6) and the USB_DP/USB_DM joints at U201. Check that 1V8 and 3V3_D are within tolerance, since the USB PHY uses both.

## 5. Buttons and LEDs

| Action | Expect |
|---|---|
| Press A/B | A relays open, B relays (K503, K504) close; B LED on |
| Press Correction | No profile yet, so the Correction LED flickers for 0.5 s and nothing else happens |
| Hold A/B 1.5 s | Relays open, active LED blinks slowly; press again to unmute |
| Power-cycle | Comes back on the pair that was selected 5 s before power-off |

## 6. Fast mute

1. With pair A closed, unplug USB. The relays must drop at once; the click comes as you unplug, not a moment later.
2. Optional, with a scope: VBUS on one channel and a relay contact (OUT A L hot at the jack, with a 1 kHz tone playing) on the other. The contact should open within ~5 ms of VBUS crossing 4.0 V, while ±5V_A are still in regulation.

## 7. Audio loopback, using the MiniFuse 4 and REW

1. Connect MiniFuse OUT 1/2 → paraRoom IN L/R, and paraRoom OUT A L → MiniFuse IN 2 through a TRS cable (line level, gain at minimum).
2. In REW, use the MiniFuse as both input and output, at 48 kHz.
3. Run each test for OUT A L/R and OUT B L/R:

| Test | Expect (uncorrected) |
|---|---|
| Gain at 1 kHz | 0 dB ± 0.5 dB through the box |
| Frequency response | Flat ± 0.5 dB from 20 Hz to 20 kHz |
| Noise floor, input shorted | below −95 dBu A-weighted at the output |
| THD+N at +4 dBu | below 0.01 % |
| Clip | starts at about +16 dBu in/out |
| Crosstalk L→R | below −80 dB |
| Inactive pair's outputs | silent (relays open) |

**If the noise floor shows 1 kHz whine or its harmonics,** suspect the charge pump (U107) or the buck (U105). Check FB103's joints and C130.

## 8. First profile

Plug in the monitors. Follow the [user guide](user-guide.md) to measure pair A and upload a profile. Then:
- `python -m pararoom state` shows `profiles A=yes`.
- Correction toggles without a click.
- The loudness stays the same in both settings.

## 9. Firmware upgrade path

Build an upgrade image and send it over USB, as described in [firmware.md](firmware.md#upgrades-over-usb). Confirm the new version with `python -m pararoom info`. This proves the box can be updated without the XTAG.
