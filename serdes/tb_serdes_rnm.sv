// Three-language Verilator --timing co-simulation testbench combining:
//   1. simbehav SV-RNM continuous lossy channel + AFE fine leaves
//   2. Chisel 7 emitted SerdesLaneDsp / Dfe / PiLoop / RsFec / FireCode / Bathtub2D
//   3. xrphy BH-compiled LinkTrain + SourceSyncDdr
module tb_serdes_rnm #(
  parameter int  LOSS_PROFILE = 2,
  parameter real PPM_OFFSET   = 500.0,
  parameter int  RUN_UI       = 100000
);
  logic clk = 1'b0;
  logic rst = 1'b1;
  always #5 clk = ~clk;

  // Channel & AFE wires (1 lane, 8-bit ADC, 6-bit PI, 16-segment SST)
  real         tx_v      [1];
  logic        tx_en     [1];
  real         rx_v      [1];
  real         rx_v_prev [1];
  real         rx_v_next [1];
  real         ui_phase  [1];
  logic        ui_slip   [1];

  logic [5:0]  pi_code;
  logic        pi_locked;
  logic [15:0] tx_sst_therm;
  logic        tx_elec_idle;
  logic [5:0]  vref_offset;
  logic [7:0]  rx_sample;
  logic [0:0]  los_detect;

  serdes_channel_rnm #(
    .LANES(1),
    .LOSS_PROFILE(LOSS_PROFILE),
    .PPM_OFFSET(PPM_OFFSET),
    .RJ_RMS_UI(0.0),
    .DJ_PP_UI(0.0)
  ) u_ch (
    .clk(clk),
    .rst_n(!rst),
    .tx_v(tx_v),
    .tx_en(tx_en),
    .rx_v(rx_v),
    .rx_v_prev(rx_v_prev),
    .rx_v_next(rx_v_next),
    .ui_phase(ui_phase),
    .ui_slip(ui_slip)
  );

  serdes_afe_rnm #(
    .LANES(1),
    .PI_BITS(6),
    .ADC_BITS(8),
    .SST_SEGS(16)
  ) u_afe (
    .clk(clk),
    .rst_n(!rst),
    .pi_code(pi_code),
    .pi_en(1'b1),
    .pi_locked(pi_locked),
    .tx_sst_therm(tx_sst_therm),
    .tx_elec_idle(tx_elec_idle),
    .vref_offset(vref_offset),
    .rx_sample(rx_sample),
    .tx_diff_en(1'b1),
    .term50_en(1'b1),
    .cm_en(1'b1),
    .los_detect(los_detect),
    .ch_rx_v(rx_v),
    .ch_rx_v_prev(rx_v_prev),
    .ch_rx_v_next(rx_v_next),
    .ch_ui_phase(ui_phase),
    .ch_tx_v(tx_v),
    .ch_tx_en(tx_en)
  );

  // Chisel 7 DSP instance
  logic        dsp_in_valid;
  logic [15:0] dsp_adc;
  logic        dsp_adapt;
  logic        dsp_fec_clear;
  logic        dsp_fec_valid;
  logic [9:0]  dsp_fec_sym;
  logic        dsp_eye_start;
  logic        dsp_out_valid;
  logic [1:0]  dsp_out_sym;
  logic [15:0] dsp_eq_sample;
  logic [5:0]  dsp_pi_code;
  logic [5:0]  dsp_pi_gray;
  logic        dsp_cdr_locked;
  logic [17:0] dsp_freq_acc;
  logic [15:0] dsp_dfe_tap0;
  logic        dsp_fec_err;
  logic [6:0]  dsp_eye_w;
  logic [6:0]  dsp_eye_h;
  logic        dsp_eye_done;

  assign dsp_adc = {{8{rx_sample[7]}}, rx_sample} <<< 6;

  SerdesLaneDsp u_dsp (
    .clock(clk),
    .reset(rst),
    .io_inValid(dsp_in_valid),
    .io_adcSample(dsp_adc),
    .io_edgeBit(1'b0),
    .io_useAlex(1'b0),
    .io_ctleBoost(8'd32),
    .io_ffeTaps_0(10'sd0),
    .io_ffeTaps_1(10'sd256),
    .io_ffeTaps_2(10'sd0),
    .io_ffeTaps_3(10'sd0),
    .io_ffeTaps_4(10'sd0),
    .io_adaptEn(dsp_adapt),
    .io_fineGear(1'b0),
    .io_fecClear(dsp_fec_clear),
    .io_fecValid(dsp_fec_valid),
    .io_fecSym(dsp_fec_sym),
    .io_eyeStart(dsp_eye_start),
    .io_eyeDwell(8'd1),
    .io_shadowBit(dsp_out_sym[0]),
    .io_outValid(dsp_out_valid),
    .io_outSym(dsp_out_sym),
    .io_eqSample(dsp_eq_sample),
    .io_piCode(dsp_pi_code),
    .io_piCodeGray(dsp_pi_gray),
    .io_cdrLocked(dsp_cdr_locked),
    .io_freqAcc(dsp_freq_acc),
    .io_dfeTap0(dsp_dfe_tap0),
    .io_fecErr(dsp_fec_err),
    .io_eyeWidth(dsp_eye_w),
    .io_eyeHeight(dsp_eye_h),
    .io_eyeDone(dsp_eye_done)
  );

  // xrphy BH-compiled LinkTrain + SourceSyncDdr
  logic [2:0]  lt_state;
  logic [1:0]  lt_op;
  logic [4:0]  lt_pre;
  logic [5:0]  lt_main;
  logic [4:0]  lt_post;
  logic        lt_trained;
  logic        lt_timeout;

  mkLinkTrainFormalTop u_lt (
    .CLK(clk),
    .RST_N(!rst),
    .step_start(1'b1),
    .step_ackBits(2'd1),
    .step_stsTrained(1'b1),
    .step_stsRxRdy(1'b1),
    .step_fom(8'hC0),
    .step_polErr(1'b0),
    .step_laneRev(1'b0),
    .step_pdBits(2'd0),
    .stateBits(lt_state),
    .opBits(lt_op),
    .tapPre(lt_pre),
    .tapMain(lt_main),
    .tapPost(lt_post),
    .trained(lt_trained),
    .timedOut(lt_timeout)
  );

  logic        ssd_tx_ready;
  logic [7:0]  ssd_tx_rise;
  logic [7:0]  ssd_tx_fall;
  logic [15:0] ssd_rx_flit;
  logic        ssd_rx_valid;
  logic [7:0]  ssd_credits;
  logic [3:0]  ssd_mask;
  logic [15:0] ssd_flit_in;
  logic        ssd_tx_val;
  logic        ssd_cred_ret;

  mkSourceSyncDdrFormalTop u_ssd (
    .CLK(clk),
    .RST_N(!rst),
    .step_txFlit(ssd_flit_in),
    .step_txVal(ssd_tx_val),
    .step_credRet(ssd_cred_ret),
    .step_mask(4'hF),
    .step_rxRise(ssd_tx_rise),
    .step_rxFall(ssd_tx_fall),
    .step_rxVal(ssd_tx_val),
    .txReady(ssd_tx_ready),
    .ddrTxRise(ssd_tx_rise),
    .ddrTxFall(ssd_tx_fall),
    .rxFlit(ssd_rx_flit),
    .rxValid(ssd_rx_valid),
    .creditsFree(ssd_credits),
    .activeLanes(ssd_mask)
  );

  // Simple LFSR PRBS-15 TX generator
  logic [14:0] lfsr;
  int          slip_cnt;
  int          gray_errs;
  int          ssd_errs;
  int          fec_clean_errs;
  int          pi_bound_errs;
  int          eye_seen_done;

  initial begin
    pi_code       = 6'd32;
    tx_sst_therm  = 16'hFFFF;
    tx_elec_idle  = 1'b0;
    vref_offset   = 6'd0;
    dsp_in_valid  = 1'b0;
    dsp_adapt     = 1'b1;
    dsp_fec_clear = 1'b1;
    dsp_fec_valid = 1'b0;
    dsp_fec_sym   = 10'd0;
    dsp_eye_start = 1'b0;
    ssd_flit_in   = 16'hA55A;
    ssd_tx_val    = 1'b0;
    ssd_cred_ret  = 1'b0;
    lfsr          = 15'h7FFF;
    slip_cnt      = 0;
    gray_errs     = 0;
    ssd_errs      = 0;
    fec_clean_errs = 0;
    pi_bound_errs = 0;
    eye_seen_done = 0;

    repeat (8) @(posedge clk);
    rst           = 1'b0;
    dsp_fec_clear = 1'b0;
    dsp_in_valid  = 1'b1;
    dsp_fec_valid = 1'b1;
    dsp_eye_start = 1'b1;
    ssd_tx_val    = 1'b1;
    ssd_cred_ret  = 1'b1;

    for (int i = 0; i < RUN_UI; i++) begin
      @(posedge clk);
      if (i == 1) dsp_eye_start = 1'b0;
      lfsr = {lfsr[13:0], lfsr[14] ^ lfsr[13]};
      tx_sst_therm = lfsr[0] ? 16'hFFFF : 16'h0000;
      pi_code = dsp_pi_code;
      ssd_flit_in = {1'b0, lfsr};
      if (ui_slip[0]) slip_cnt++;
      if (dsp_pi_gray !== (dsp_pi_code ^ (dsp_pi_code >> 1))) gray_errs++;
      if ($signed(dsp_freq_acc) > 18'sd10240 || $signed(dsp_freq_acc) < -18'sd10240) pi_bound_errs++;
      if (dsp_fec_err) fec_clean_errs++;
      if (ssd_credits > 8'd4 || ssd_mask == 4'd0) ssd_errs++;
      if (dsp_eye_done) eye_seen_done = 1;
    end

    // Ensure clean SourceSyncDDR loopback & LinkTrain convergence
    if (!lt_trained || lt_timeout) ssd_errs++;
    if (gray_errs != 0 || pi_bound_errs != 0 || fec_clean_errs != 0 || ssd_errs != 0 || !eye_seen_done || !pi_locked) begin
      $display("FAIL_COSIM gray=%0d pi_bound=%0d fec_clean=%0d ssd=%0d eye_done=%0d pi_lock=%0d lt=%0d",
               gray_errs, pi_bound_errs, fec_clean_errs, ssd_errs, eye_seen_done, pi_locked, lt_trained);
      $finish(1);
    end
    $display("PASS_COSIM run_ui=%0d slips=%0d eye_w=%0d eye_h=%0d lt_trained=%0d ssd_credits=%0d pi_lock=%0d",
             RUN_UI, slip_cnt, dsp_eye_w, dsp_eye_h, lt_trained, ssd_credits, pi_locked);
    $finish(0);
  end
endmodule
