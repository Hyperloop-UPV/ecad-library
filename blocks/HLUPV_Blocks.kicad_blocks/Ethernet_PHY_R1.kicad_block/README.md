# Ethernet_PHY_R1

3.3 V, 10/100 Mb/s Ethernet PHY with a KSZ8041TLI, 50 MHz oscillator and
7499011222A non-PoE MagJack. Reference designators below are local to the block.

## Connections

| Direction at block | Nets |
| --- | --- |
| Supply | `+3V3` (3.135–3.465 V), global `GND` |
| From MAC | `TXD0`, `TXD1`, `TXEN`, `MDC`, `PHY_RST` (active low) |
| To MAC | `RXD0`, `RXD1`, `CRS` (CRS_DV), `MCU_CLK_50M`, `LAN_INTE` (active low by default) |
| Bidirectional | `MDIO` (4.7 kΩ pull-up fitted) |

Use the oscillator as the common RMII reference. Configure the MAC clock
pin as an input. Check oscillator loading, reset timing and the MAC pin
states during reset. The intended strap values are RMII (`CONFIG[2:0] = 001`)
and PHY address 1. The block uses 1 kΩ pull-downs
on the PHY side of RXD0, RXD1 and CRS_DV and on local `RXER`, and a 4.7 kΩ
MDIO pull-up. U3 pins 38 and 39 are grounded. See
[Microchip DS00002436B](https://ww1.microchip.com/downloads/en/DeviceDoc/00002436B.pdf),
Tables 2-1 and 2-2 and §§3.13, 3.21 and 7.6.

The reset network uses R29 (10 kΩ) and C26 (10 µF). Hold reset low
for at least 10 ms after the rails stabilize and wait at least 100 µs
after release before MDIO access. Check discharge current and rapid power
cycling. For an actively driven reset, review the isolation and discharge
diodes in §7.11, Fig. 7-14; they are absent from this block.

## Layout and integration

- Place J1 at the board edge and check the enclosure, overhang, holes and
  cable access. Keep J1 pins 4/5 on `+3V3` with C19 (10 µF) to GND and pin
  8 on GND. Keep both shell tabs and RV2–RV5 returns on `ETH_Shield`.
- Preserve the 49 shield stitching vias and the single FB9–FB10 series
  connection to GND. Extend the shield zone to the intended inner layers
  and clear the circuit planes from that region. Verify clearances and ESD
  paths for the installation.
- Add the outline and `GND`/`+3V3` planes. Preserve short decoupling paths,
  the 1.8 V supply branches from U3.6, and soldering access around Y2 and
  its capacitors. Refill zones and check all via connections. Confirm the
  filtered rails are driven before adding any necessary ERC power flags.
- Recalculate geometry for the actual stackup. Use 100 Ω differential for
  `TX_P/N` and `RX_P/N`, and 50 Ω single-ended for RMII and both clock
  branches, including the `_HF` nets and oscillator output. Maintain a
  continuous reference plane. Project net classes and rules must be set
  on the destination board.

## Length checks

Target ≤5 mm spread within each group. KiCad 10 routed lengths for the
saved copper give these spreads before routing to the MAC:

| Group | PHY side | MAC side | Sum of both sides per signal, then max − min |
| --- | ---: | ---: | ---: |
| TXD0, TXD1, TXEN | 2.38 mm | 4.18 mm | 1.80 mm |
| RXD0, RXD1, CRS_DV | 2.79 mm | 3.37 mm | 0.65 mm |

MDI within-pair differences are 1.41 mm TX and 3.91 mm RX. The clock
branches after R24/R25 are 26.37 mm to the PHY and 4.18 mm toward the
MAC. Finish the MAC route and recheck both paths from Y2. Recheck the
complete TX and RX paths across their series resistors as well as each
individual copper group. Verify timing against the actual MAC and PHY.

Standalone checks report missing parent connections, drivers, planes and
outline, open interface stubs and clock skew. Repeat ERC, schematic parity
and DRC after integration. Check the specified passive ratings against the
operating temperature, applied voltage and power dissipation. Verify the
effective capacitance at DC bias, especially for the reset and bulk capacitors.
