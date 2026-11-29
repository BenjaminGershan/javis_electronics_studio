from skidl import *

vcc  = Net('VCC_5V')
gnd  = Net('GND')
ctrl = Net('GPIO_CTRL')

vcc.drive  = POWER
gnd.drive  = POWER
ctrl.drive = OUTPUT

r_base = Part('Device', 'R', value='1K', footprint='Resistor_SMD:R_0805_2012Metric')
r_led  = Part('Device', 'R', value='220', footprint='Resistor_SMD:R_0805_2012Metric')
led    = Part('Device', 'LED', value='Green', footprint='LED_SMD:LED_0805_2012Metric')
q1     = Part('Device', 'Q_NPN_BEC', value='2N3904', footprint='Package_TO_SOT_SMD:SOT-23')

ctrl += r_base[1]
r_base[2] += q1['B']

vcc += r_led[1]
r_led[2] += led['A']
led['K'] += q1['C']
q1['E'] += gnd

ERC()
generate_netlist()
