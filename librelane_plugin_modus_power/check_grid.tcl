# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Han (JWHaan)
#
# Run OpenROAD's power grid check on the finished grid. Each net gets two
# files: OpenROAD's list of faults, and the outcome of the check itself. The
# step reads both, so a check that never ran cannot look like a good one.
source $::env(SCRIPTS_DIR)/openroad/common/io.tcl
read_current_odb
source $::env(SCRIPTS_DIR)/openroad/common/set_power_nets.tcl

foreach net "$::env(VDD_NETS) $::env(GND_NETS)" {
    set report $::env(STEP_DIR)/$net-grid-errors.rpt
    # OpenROAD writes no report for a net without faults.
    close [open $report "w"]

    if { [catch {check_power_grid -net $net -error_file $report} message] } {
        set status "failed: $message"
    } else {
        set status "connected"
    }

    set file [open $::env(STEP_DIR)/$net-grid-status.txt "w"]
    puts $file $status
    close $file
}
