// Two-power-domain example for the SiliconForge Fusion Compiler + UPF flow.
//   PD_TOP : always-on domain (input register, control)
//   PD_SW  : switchable domain (the increment datapath), isolated at its outputs
// The domain assignment lives in upf/mv_top.upf; this RTL is domain-agnostic.
module mv_top (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       iso_en,      // isolation enable for PD_SW outputs
    input  logic       pwr_sw_en,   // power switch enable for PD_SW
    input  logic [7:0] din,
    output logic [7:0] dout
);

  logic [7:0] ao_data;  // always-on register (PD_TOP)
  logic [7:0] sw_data;  // switchable datapath register (PD_SW)

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) ao_data <= '0;
    else ao_data <= din;
  end

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) sw_data <= '0;
    else sw_data <= ao_data + 8'd1;
  end

  // Isolation clamp (value 0) on the switchable domain's output.
  assign dout = iso_en ? 8'd0 : sw_data;

endmodule
