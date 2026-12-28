# Makefile
# See https://docs.cocotb.org/en/stable/quickstart.html for more info

# defaults
SIM ?= icarus
FST ?= -fst # Use more efficient FST format
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(PWD)/../src
PROJECT_SOURCES = project.sv host.sv core.sv voice.sv hear.sv memory.sv

# Behavioural model of the IHP SRAM macro (RTL and gate level simulation).
SRAM_MODEL = $(PWD)/sram_model/RM_IHPSG13_1P_512x16_c2_bm_bist.v $(PWD)/sram_model/RM_IHPSG13_1P_1024x16_c2_bm_bist.v $(PWD)/sram_model/RM_IHPSG13_1P_core_behavioral_bm_bist.v
VERILOG_SOURCES += $(SRAM_MODEL)
COMPILE_ARGS += -DFUNCTIONAL -DSIM
ifeq ($(SIM),verilator)
COMPILE_ARGS += --timing --no-assert -O3 -Wno-fatal -Wno-WIDTH -Wno-TIMESCALEMOD -Wno-DECLFILENAME -Wno-UNOPTFLAT --timescale 1ns/1ps --x-initial unique
PLUSARGS += +verilator+rand+reset+2 +verilator+seed+$(or $(WAKE),1)
endif

ifneq ($(GATES),yes)

# RTL simulation:
SIM_BUILD				= sim_build/rtl_$(SIM)
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))

else

# Gate level simulation:
SIM_BUILD				= sim_build/gl
COMPILE_ARGS    += -DGL_TEST
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
# The flip-flops and latches get a delay of 0.1 ns in a copy, see delay.py
CELLS = $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v
DELAYED_CELLS = $(SIM_BUILD)/$(PDK_CELL_PREFIX)_stdcell.v
VERILOG_SOURCES += $(DELAYED_CELLS)

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(PWD)/gate_level_netlist.v

endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR) $(if $(filter icarus,$(SIM)),-g2012)
COMPILE_ARGS 		+= $(if $(DUMP),-DDUMP)

# Include the testbench sources:
VERILOG_SOURCES += $(PWD)/tb.v
TOPLEVEL = tb

# List test modules to run, separated by commas and without the .py suffix:
COCOTB_TEST_MODULES = test,links,learned,damage

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim

# After the include, so that it does not become the default target. It runs every time, so an old
# copy never hides a change of the PDK, and it leaves a copy that is still right alone.
ifeq ($(GATES),yes)
.PHONY: always
$(DELAYED_CELLS): $(CELLS) always | $(SIM_BUILD)
	$(PYTHON_BIN) delay.py $< $@
endif
