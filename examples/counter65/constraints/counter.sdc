# Standard SDC — portable across Genus, DC, and friends by construction.
create_clock -name clk -period 2.0 [get_ports clk]
set_input_delay  -clock clk 0.4 [remove_from_collection [all_inputs] [get_ports clk]]
set_output_delay -clock clk 0.4 [all_outputs]
