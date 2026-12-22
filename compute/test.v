module test;
reg clk=0,rst=0,valid=0,ready=0;
always #5 clk=~clk;
integer fi,fo,ni,no,i,j,cycles,seed=7919,packets,start_cycle;
reg [31:0] data,expected,held;
reg last,wantlast,stall,heldlast,accepted,randomize;
wire take,send,finish;
wire [31:0] out;
wire [3:0] keep;
vision dut(clk,rst,data,valid,take,last,out,send,ready,finish,keep);
initial begin
 randomize=!$test$plusargs("ideal");
 fi=$fopen("input.txt","r");fo=$fopen("output.txt","r");
 if(!fi||!fo)$fatal(1,"vectors");
 repeat(4)@(negedge clk);
 rst=1;stall=0;cycles=0;packets=0;i=0;j=0;start_cycle=0;
 ni=$fscanf(fi,"%h %b",data,last);no=$fscanf(fo,"%h %b",expected,wantlast);
 while(no==2 || ni==2)begin
  if(!valid)valid=ni==2 && (!randomize||($random(seed)&7)!=0);
  ready=!randomize||($random(seed)&3)!=0;
  @(posedge clk);
  if(stall && (send!==1'b1||held!==out||heldlast!==finish))$fatal(1,"unstable AXIS");
  stall=send&&!ready;held=out;heldlast=finish;
  if(send&&ready)begin
   if(no!=2||out!==expected||finish!==wantlast||keep!==15)
    $fatal(1,"word %0d got %h/%b expected %h/%b",j,out,finish,expected,wantlast);
   if(finish)begin
    packets=packets+1;
    if(!randomize)$display("packet %0d: %0d cycles",packets,cycles+1-start_cycle);
    start_cycle=cycles+1;
   end
   no=$fscanf(fo,"%h %b",expected,wantlast);j=j+1;
  end
  accepted=valid&&take;
  @(negedge clk);
  if(accepted)begin
   i=i+1;valid=0;ni=$fscanf(fi,"%h %b",data,last);
  end
  cycles=cycles+1;
  if(cycles>3000000)$fatal(1,"timeout");
 end
 ready=1;valid=0;
 repeat(20)begin @(posedge clk);if(send)$fatal(1,"extra output");end
 if(!packets||!j||!take||!$feof(fi)||!$feof(fo))$fatal(1,"incomplete %d %d %b",ni,no,take);
 $display("PASS packets=%0d input_words=%0d output_words=%0d cycles=%0d",packets,i,j,cycles);
 $finish;
end
endmodule
