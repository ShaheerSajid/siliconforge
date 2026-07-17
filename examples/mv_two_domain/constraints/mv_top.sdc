# Standard SDC — portable across tools.
create_clock -name clk -period 2.0 [get_ports clk]
set_input_delay  -clock clk 0.4 [remove_from_collection [all_inputs] [get_ports clk]]
set_output_delay -clock clk 0.4 [all_outputs]
