# CAN_Transceiver_R1

Single CAN physical-layer node for 3.3 V MCU logic and a 5 V TJA1051T/3.
Interfaces: CAN_TX, CAN_RX, SLNT, VIO, +5 V, GND, CAN_P, and CAN_N.

Enable termination only at a physical bus end; keep optional C5/C6 DNP unless
validated for the bus. On insertion, connect GND to the board plane and verify
CAN-pair width and spacing for the destination stackup.
