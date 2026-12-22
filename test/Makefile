# Makefile
# See https://docs.cocotb.org/en/stable/quickstart.html for more info

# defaults
SIM ?= icarus
FST ?= -fst # Use more efficient FST format
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(CURDIR)/../src

# The top module and the source files, as info.yaml has them
PROJECT := $(shell $(shell cocotb-config --python-bin) -c "import yaml; p = yaml.safe_load(open('../info.yaml'))['project']; print(p['top_module'], *p['source_files'])")
ifeq ($(PROJECT),)
$(error cannot read top_module and source_files from ../info.yaml)
endif
PROJECT_SOURCES = $(wordlist 2,$(words $(PROJECT)),$(PROJECT))
COMPILE_ARGS += -DTOP=$(firstword $(PROJECT))

ifneq ($(GATES),yes)

# RTL simulation:
SIM_BUILD				= sim_build/rtl
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))

else

# Gate level simulation:
SIM_BUILD				= sim_build/gl
COMPILE_ARGS    += -DGL_TEST
COMPILE_ARGS    += -DFUNCTIONAL
COMPILE_ARGS    += -DSIM
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(CURDIR)/gate_level_netlist.v

endif

# Behaviour of the SRAM macro. A module that no source file declares is looked up here under its own
# name, so this changes nothing for a design without the macro. The model is ours, has no delays and has
# the signal pins only. Not tried yet: a netlist from the real build that holds the macro. If that names
# power pins, or its timing needs the vendor's model, put the PDK's file into VERILOG_SOURCES instead.
MACRO_MODELS ?= $(CURDIR)/../factory/fixtures/macros/model
COMPILE_ARGS += -y $(MACRO_MODELS)

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR)

# Include the testbench sources:
VERILOG_SOURCES += $(CURDIR)/tb.v
TOPLEVEL = tb

# List test modules to run, separated by commas and without the .py suffix:
COCOTB_TEST_MODULES = test

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim
