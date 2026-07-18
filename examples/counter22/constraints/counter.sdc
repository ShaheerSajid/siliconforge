# Standard SDC — portable across Genus, DC, and friends by construction.
# 2 ns (500 MHz): 22nm ULL is much faster than 65nm, so the 16x16 MAC has ample
# margin here. Relax if timing does not close on your corner.
create_clock -name clk -period 2.0 [get_ports clk]
set_input_delay  -clock clk 0.2 [remove_from_collection [all_inputs] [get_ports clk]]
set_output_delay -clock clk 0.2 [all_outputs]
