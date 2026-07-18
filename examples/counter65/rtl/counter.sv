// Multiply-accumulate — deliberately bigger than a trivial counter (a 16x16
// multiplier + registered operands + a 32-bit accumulator, ~64 flops) so the
// P&R optimizers have real work (the trivial 8-flop counter tripped an Innovus
// optDesign edge case). Module name kept as `counter` so design.yaml is unchanged.
module counter #(
    parameter int W = 16
) (
    input  logic             clk,
    input  logic             rst_n,
    input  logic             en,
    input  logic [W-1:0]     a,
    input  logic [W-1:0]     b,
    output logic [2*W-1:0]   count
);

  logic [W-1:0]   a_q, b_q;
  logic [2*W-1:0] acc;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      a_q <= '0;
      b_q <= '0;
      acc <= '0;
    end else if (en) begin
      a_q <= a;
      b_q <= b;
      acc <= acc + a_q * b_q;
    end
  end

  assign count = acc;

endmodule
