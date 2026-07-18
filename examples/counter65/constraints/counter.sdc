# Standard SDC — portable across Genus, DC, and friends by construction.
# 6 ns (167 MHz): comfortable for the 16x16 MAC on 65nm so timing closes cleanly.
create_clock -name clk -period 6.0 [get_ports clk]
set_input_delay  -clock clk 0.4 [remove_from_collection [all_inputs] [get_ports clk]]
set_output_delay -clock clk 0.4 [all_outputs]
